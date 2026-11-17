"""See the collaboration README for environment and data scope."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json

from sqlalchemy import bindparam, case, cast, func, Numeric, String, text
from sqlalchemy.exc import SQLAlchemyError

from .detail_models import StoreDetailRow, StoreDetailSnapshot
from .models import StoreProfile
from .operating import as_date, days, decimal, timestamp
from .sources import _read, _validate_range, fba_pool_key, resolve_shop
from .listing_details import read_listing_details
from .inventory_history import read_inventory_history, INVENTORY_HISTORY_SCOPE
from .listing_history import read_listing_history, LISTING_HISTORY_SCOPE

UTC = timezone.utc
MAX_ROWS = 50000
MAX_LOCAL_SKUS = 2000
DOMAINS = {
    "inventory_history": ("fba_history", INVENTORY_HISTORY_SCOPE),
    "listing_history": ("amazon_listing_submission_events", LISTING_HISTORY_SCOPE),
    "listing_catalog": ("listing", "本站当前非删除Seller SKU目录，区分大小写并包含父体；目录日期不代表核验首次创建日"),
    "fba_inventory": ("fba", "本站SID当前FBA物理库存池；已发在途与入库中，不包含计划入库"),
    "local_inventory": ("listing+cangku", "当前Listing SKU的本店专属本地库存；全部仓库，不含公共0或其他店铺，不代表无Listing商品库存"),
    "balance": ("amz_shop_balance", "店铺余额历史留档，按记录日；不是实时可提现金额，不以正余额回退覆盖最新零或负余额"),
    "operating_expenses": ("margin", "订单利润表已记录成本与费用；按源业务日、原币和原符号，不等同已付款或最终结算，不将成本合计与分项重复相加"),
}
MONEY_DOMAINS = {"balance", "operating_expenses"}
HISTORY_DOMAINS = {"operating_expenses", "inventory_history", "listing_history"}
INDEPENDENT_DOMAINS = {"listing_catalog", "inventory_history", "listing_history"}
DEFAULT_DETAIL_DOMAINS = ("fba_inventory", "local_inventory", "balance", "operating_expenses")
EXPENSE_COLUMNS = {
    "total_costs": "订单成本合计", "purchase_costs": "采购成本", "other_costs": "其他成本",
    "selling_fee": "平台费", "fulfillment_fee": "FBA发货费", "other_order_fee": "其他订单费用",
    "total_stock_fee": "仓储费", "spend": "广告花费", "promotion_fee": "促销费",
}
SUMMARY_DOMAINS = {"listing_count": "listing_catalog", "fba_in_transit": "fba_inventory", "fba_unsellable": "fba_inventory",
                   "local_available": "local_inventory", "balance": "balance", "operating_expenses": "operating_expenses",
                   "inventory_history": "inventory_history", "listing_history": "listing_history"}


def key_for(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def quantity(value):
    result = decimal(value)
    return int(result) if result is not None and result >= 0 and result == result.to_integral_value() else None


def total_known(values):
    values = list(values)
    return sum(values) if values and all(v is not None for v in values) else None


def metric(value, domain, *, error=None, **extra):
    source, scope = DOMAINS[domain]
    return {"value": value, "quality": "OK" if value is not None and not error else "MISSING",
            "coverage_status": "OBSERVED" if value is not None else "UNKNOWN", "source": source,
            "scope": scope, "error_code": error or (None if value is not None else "NO_DATA"),
            "source_as_of": None, "synced_at": None, **extra}


def checked_sid(profile, *, integer=False):
    sid = str(profile.sid or "")
    if not sid or (integer and not sid.isdigit()):
        raise ValueError("IDENTITY_UNBOUND")
    return int(sid) if integer else sid


def read_fba_details(conn, profile, first, last):
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ ASIN, Warehouse, MSKU, FNSKU,
        FBA_Available, In_Transit_Standard, In_Stocking, Planned_Stock_In, Unsellable
        FROM fba WHERE sid=:sid LIMIT 50001""", {"sid": checked_sid(profile)})
    if len(rows) > MAX_ROWS:
        raise ValueError("SOURCE_ROW_LIMIT")
    pools = {}
    for row in rows:
        identity = fba_pool_key(row)
        if identity is None:
            raise ValueError("INVENTORY_IDENTITY_MISSING")
        values = {"available": quantity(row["FBA_Available"]), "inbound_shipped": quantity(row["In_Transit_Standard"]),
                  "inbound_receiving": quantity(row["In_Stocking"]), "planned_inbound": quantity(row["Planned_Stock_In"]),
                  "unsellable": quantity(row["Unsellable"])}
        values["in_transit"] = total_known([values["inbound_shipped"], values["inbound_receiving"]])
        item = {"asin": row["ASIN"], "warehouse": identity[0], "seller_sku": identity[1], "fnsku": identity[2], **values}
        if identity in pools and pools[identity] != item:
            raise ValueError("INVENTORY_POOL_CONFLICT")
        pools[identity] = item
    records = [{"record_key": key_for(identity), "record_date": None, "payload": item}
               for identity, item in sorted(pools.items())]
    summary = {"fba_in_transit": metric(total_known(r["payload"]["in_transit"] for r in records), "fba_inventory"),
               "fba_unsellable": metric(total_known(r["payload"]["unsellable"] for r in records), "fba_inventory")}
    return records, summary


def read_local_details(conn, profile, first, last):
    sid = checked_sid(profile)
    
    offers = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ local_sku FROM listing
        WHERE sid=:sid AND (is_delete IS NULL OR is_delete IN ('0','')) LIMIT 50001""", {"sid": sid})
    if len(offers) > MAX_ROWS:
        raise ValueError("SOURCE_ROW_LIMIT")
    skus = sorted({r["local_sku"] for r in offers if isinstance(r["local_sku"], str) and r["local_sku"].strip()})
    if len(skus) > MAX_LOCAL_SKUS:
        raise ValueError("LOCAL_SKU_LIMIT")
    rows = []
    exact_sku = "BINARY sku" if conn.dialect.name == "mysql" else "sku COLLATE BINARY"
    selected_skus = set(skus)
    for offset in range(0, len(skus), 200):
        statement = text(f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ wid, cangku_name, product_id, sku,
            seller_id, fnsku, product_valid_num, product_bad_num, product_lock_num, quantity_receive
            FROM cangku WHERE sku IN :skus AND {exact_sku} IN :skus
            AND seller_id=:sid LIMIT 50001""").bindparams(bindparam("skus", expanding=True))
        batch = [dict(r) for r in conn.execute(statement, {"skus": skus[offset:offset + 200], "sid": sid}).mappings()]
        
        rows.extend(r for r in batch if r["sku"] in selected_skus and str(r["seller_id"]) == sid)
        if len(batch) > MAX_ROWS or len(rows) > MAX_ROWS:
            raise ValueError("SOURCE_ROW_LIMIT")
    records, seen = [], Counter()
    for row in rows:
        if not row["wid"] or not row["sku"]:
            raise ValueError("INVENTORY_IDENTITY_MISSING")
        payload = {"warehouse_id": row["wid"], "warehouse": row["cangku_name"], "sku": row["sku"],
                   "product_id": row["product_id"], "fnsku": row["fnsku"], "seller_id": sid,
                   "available": quantity(row["product_valid_num"]), "bad": quantity(row["product_bad_num"]),
                   "locked": quantity(row["product_lock_num"]), "purchase_pending": quantity(row["quantity_receive"])}
        fingerprint = key_for(row)
        seen[fingerprint] += 1  
        records.append({"record_key": fingerprint + ":" + str(seen[fingerprint]), "record_date": None, "payload": payload})
    return records, {"local_available": metric(total_known(r["payload"]["available"] for r in records), "local_inventory",
                                                candidate_skus=len(skus), scope_complete=False)}


def read_balance_details(conn, profile, first, last):
    shop = resolve_shop(conn, profile)
    nations = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ Country_name_where_the_mall_is_located AS nation
        FROM amz_shop_list WHERE sid=:sid LIMIT 2""", {"sid": checked_sid(profile, integer=True)})
    if len(nations) != 1 or not isinstance(nations[0]["nation"], str) or not nations[0]["nation"].strip():
        raise ValueError("BALANCE_SITE_UNVERIFIED")
    nation = nations[0]["nation"]
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ id, shop_name, shop_nation, record_date,
        shop_balance, ins_datetime, up_dateime FROM amz_shop_balance
        WHERE shop_name=:shop AND shop_nation=:nation AND record_date<=:last ORDER BY record_date DESC, id DESC LIMIT 366""",
                 {"shop": shop["Shop_Name"], "nation": nation, "last": last.isoformat()})
    
    currency = str(profile.currency or "").strip().upper() or None
    records = []
    for row in rows:
        if row["shop_name"] != shop["Shop_Name"] or row["shop_nation"] != nation:
            raise ValueError("SHOP_NAME_AMBIGUOUS")
        day = as_date(row["record_date"])
        if day is None:
            raise ValueError("SOURCE_DATE_INVALID")
        amount = decimal(row["shop_balance"])
        records.append({"record_key": str(row["id"]), "record_date": day,
                        "payload": {"source_id": str(row["id"]), "record_date": str(day), "source_nation": row["shop_nation"],
                                    "amount": str(amount) if amount is not None else None, "currency": currency,
                                    "currency_basis": "VERIFIED_PROFILE" if currency else "UNVERIFIED"}})
    current = records[0]["payload"] if records else {}
    latest = [r for r in records if r["record_date"] == records[0]["record_date"]] if records else []
    if len(latest) > 1:
        raise ValueError("BALANCE_SITE_AMBIGUOUS")
    amount = current.get("amount") if currency else None
    summary = {"balance": metric(amount, "balance", error="CURRENCY_UNVERIFIED" if records and not currency else None,
                                  currency=currency, record_date=current.get("record_date"),
                                  history_truncated=len(rows) == 366)}
    return records, summary


def read_expense_details(conn, profile, first, last):
    _validate_range(first, last)
    columns = ", ".join(EXPENSE_COLUMNS)
    rows = _read(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ datetime, seller_sku, sid, ASIN, SKU, Currency, is_parent,
        {columns} FROM margin WHERE sid=:sid AND datetime>=:first AND datetime<=:last LIMIT 50001""",
                 {"sid": checked_sid(profile, integer=True), "first": first.isoformat(), "last": last.isoformat()})
    if len(rows) > MAX_ROWS:
        raise ValueError("SOURCE_ROW_LIMIT")
    records, totals, missing = [], defaultdict(lambda: defaultdict(Decimal)), defaultdict(set)
    uncertain_grain = set()
    for row in rows:
        day = as_date(row["datetime"])
        currency = str(row["Currency"] or "").strip().upper() or None
        if day is None or not first <= day <= last or not row["seller_sku"] or not row["ASIN"]:
            raise ValueError("EXPENSE_IDENTITY_MISSING")
        values = {}
        if row["is_parent"] not in (False, 0, "0"):
            uncertain_grain.add(currency)
        for column in EXPENSE_COLUMNS:
            amount = decimal(row[column])
            values[column] = str(amount) if amount is not None else None
            if amount is None:
                missing[currency].add(column)
            else:
                totals[currency][column] += amount
        records.append({"record_key": key_for([str(day), row["seller_sku"], row["sid"], row["ASIN"]]), "record_date": day,
                        "payload": {"seller_sku": row["seller_sku"], "asin": row["ASIN"], "sku": row["SKU"],
                                    "currency": currency, "is_parent": row["is_parent"], "components": values}})
    currencies = sorted({r["payload"]["currency"] for r in records}, key=lambda c: c or "")
    amounts = [{"currency": currency, "components": {column: None if currency in uncertain_grain or column in missing[currency] else str(totals[currency][column])
                                                        for column in EXPENSE_COLUMNS}} for currency in currencies]
    summary = {"operating_expenses": metric(None, "operating_expenses", amounts=amounts,
        quality=("PARTIAL" if missing or uncertain_grain or not all(currencies) else "OK") if records else "MISSING",
        coverage_status="OBSERVED" if records else "UNKNOWN",
        error="PARENT_GRAIN_UNVERIFIED" if uncertain_grain else "SOURCE_COVERAGE_UNVERIFIED" if records else "NO_DATA",
        component_labels=EXPENSE_COLUMNS,
        period_from=str(first), period_to=str(last), settlement="PROVISIONAL", date_basis="SOURCE_BUSINESS_DATE",
        note="分项独立展示；订单成本合计不包含全部平台费用，且不得与采购/其他成本再次相加。")}
    return records, summary


READERS = {"listing_catalog": read_listing_details, "fba_inventory": read_fba_details, "local_inventory": read_local_details,
           "balance": read_balance_details, "operating_expenses": read_expense_details,
           "inventory_history": read_inventory_history, "listing_history": read_listing_history}


def empty_summary(domain):
    return {key: metric(None, domain) for key, source_domain in SUMMARY_DOMAINS.items() if source_domain == domain}


def expense_coverage(previous, records, first, last, now, *, error_code=None):
    """Keep per-period freshness separate from the latest rolling refresh's timestamp."""
    coverage = {}
    for part in previous.get("coverage_periods", []):
        for day in days(as_date(part["from"]), as_date(part["to"])):
            coverage[day] = {k: v for k, v in part.items() if k not in {"from", "to"}}
    observed = {r["record_date"] for r in records}
    for day in days(first, last):
        old = coverage.get(day, {})
        coverage[day] = {"status": "ERROR" if error_code else "OBSERVED" if day in observed else "NO_DATA",
                         "synced_at": now.isoformat() if day in observed else old.get("synced_at"),
                         "attempted_at": now.isoformat(), "error_code": error_code}
    result = []
    for day, value in sorted(coverage.items()):
        if result and as_date(result[-1]["to"]) + timedelta(days=1) == day and all(result[-1].get(k) == v for k, v in value.items()):
            result[-1]["to"] = str(day)
        else:
            result.append({"from": str(day), "to": str(day), **value})
    return result


def expense_cache_summary(db, profile_id, first, last):
    """Aggregate only the requested cache interval in SQL, without loading all JSON rows."""
    payload = StoreDetailRow.payload
    currency = payload["currency"].as_string()
    parent = cast(payload["is_parent"].as_string(), String)
    columns = [currency.label("currency"), func.count().label("records"),
               func.sum(case((parent.in_(["0", "false"]), 0), else_=1)).label("parents")]
    for key in EXPENSE_COLUMNS:
        amount = payload["components"][key].as_string()
        columns.extend([func.sum(cast(amount, Numeric(38, 10))).label(key),
                        func.sum(case((amount.is_(None), 1), else_=0)).label("missing_" + key)])
    rows = db.query(*columns).filter(StoreDetailRow.profile_id == profile_id,
        StoreDetailRow.domain == "operating_expenses", StoreDetailRow.record_date.between(first, last)).group_by(currency).all()
    amounts = []
    for row in rows:
        amounts.append({"currency": row.currency, "components": {
            key: None if row.parents or getattr(row, "missing_" + key) else format(getattr(row, key).normalize(), "f")
            for key in EXPENSE_COLUMNS}})
    partial = any(row.parents or row.currency is None or any(getattr(row, "missing_" + key) for key in EXPENSE_COLUMNS) for row in rows)
    return metric(None, "operating_expenses", amounts=amounts, component_labels=EXPENSE_COLUMNS,
                  quality="PARTIAL" if partial else "OK" if rows else "MISSING",
                  coverage_status="OBSERVED" if rows else "UNKNOWN", settlement="PROVISIONAL",
                  period_from=str(first), period_to=str(last), date_basis="SOURCE_BUSINESS_DATE",
                  error="SOURCE_COVERAGE_UNVERIFIED" if rows else "NO_DATA")


def refresh_shop_details(db, profile, conn, first, last, *, domains=None, now=None):
    """Explicit scheduler/admin entry point. No commits; Portal write failure aborts caller transaction."""
    _validate_range(first, last)
    domains = list(dict.fromkeys(domains or DEFAULT_DETAIL_DOMAINS))
    if set(domains) - DOMAINS.keys():
        raise ValueError("DETAIL_DOMAIN_UNSUPPORTED")
    now = timestamp(now or datetime.now(UTC))
    outcomes, refreshed = {}, {}
    if not db.query(StoreProfile).filter_by(id=profile.id).with_for_update().first():
        raise ValueError("PROFILE_NOT_FOUND")
    for domain in domains:
        snapshot = db.get(StoreDetailSnapshot, (profile.id, domain))
        if snapshot is None:
            snapshot = StoreDetailSnapshot(profile_id=profile.id, domain=domain, source=DOMAINS[domain][0],
                                           scope=DOMAINS[domain][1], summary=empty_summary(domain), record_count=0)
            db.add(snapshot)
        refreshed[domain] = snapshot
        snapshot.attempted_at = now
        previous_period = dict((snapshot.summary or {}).get(domain, {}))
        try:
            records, summary = READERS[domain](conn, profile, first, last)
        except (SQLAlchemyError, ValueError) as exc:
            code = str(exc) if isinstance(exc, ValueError) and str(exc).isupper() and len(str(exc)) < 80 else "SOURCE_UNAVAILABLE"
            snapshot.quality, snapshot.error_code = "ERROR", code
            snapshot.summary = {key: {**value, "quality": "ERROR", "error_code": code} for key, value in snapshot.summary.items()}
            if domain in HISTORY_DOMAINS:
                snapshot.summary = {domain: {**snapshot.summary[domain],
                    "coverage_periods": expense_coverage(previous_period, [], first, last, now, error_code=code)}}
            outcomes[domain] = {"status": "ERROR", "error_code": code}
            continue
        for value in summary.values():
            value["synced_at"] = now.isoformat()
            value["detail_domain"] = domain
        existing = db.query(StoreDetailRow).filter_by(profile_id=profile.id, domain=domain)
        if domain in HISTORY_DOMAINS:
            
            
            observed_dates = {r["record_date"] for r in records}
            existing.filter(StoreDetailRow.record_date.in_(observed_dates)).delete(synchronize_session=False)
            summary[domain]["coverage_periods"] = expense_coverage(previous_period, records, first, last, now)
        else:
            existing.delete(synchronize_session=False)
        db.add_all(StoreDetailRow(profile_id=profile.id, domain=domain, **r) for r in records)
        snapshot.summary, snapshot.record_count = summary, len(records)
        snapshot.period_from, snapshot.period_to = (first, last) if domain in HISTORY_DOMAINS else (None, last)
        snapshot.synced_at = now
        snapshot.quality = ("OK" if all(v["quality"] == "OK" for v in summary.values()) else "PARTIAL") if records else "MISSING"
        snapshot.error_code = None if snapshot.quality == "OK" else "INCOMPLETE_SOURCE_VALUES"
        outcomes[domain] = {"status": snapshot.quality, "rows": len(records)}
    
    
    if set(domains) <= INDEPENDENT_DOMAINS:
        db.flush()
        return {"profile_id": profile.id, "domains": outcomes}
    
    
    from .operating_models import OperatingSnapshot
    from .sources import _empty_snapshot
    combined = db.get(OperatingSnapshot, profile.id)
    if combined is None:
        combined = OperatingSnapshot(profile_id=profile.id, metrics=_empty_snapshot())
        db.add(combined)
    metrics = dict(combined.metrics or {})
    for domain in domains:
        if domain not in INDEPENDENT_DOMAINS:
            metrics.update(refreshed[domain].summary)
    combined.metrics = metrics
    db.flush()
    return {"profile_id": profile.id, "domains": outcomes}


def snapshot_output(db, profile_id, domain, *, now=None):
    row = db.get(StoreDetailSnapshot, (profile_id, domain))
    result = {"source": DOMAINS[domain][0], "scope": DOMAINS[domain][1], "summary": empty_summary(domain),
              "quality": "MISSING", "error_code": "NOT_REFRESHED", "record_count": 0,
              "period_from": None, "period_to": None, "source_as_of": None, "synced_at": None}
    if row is not None:
        result.update({key: getattr(row, key) for key in result})
        synced = timestamp(row.synced_at)
        if row.quality == "OK" and synced and timestamp(now or datetime.now(UTC)) - synced > timedelta(hours=24):
            result["quality"], result["error_code"] = "STALE", "SNAPSHOT_STALE"
    return result
