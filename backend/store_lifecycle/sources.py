"""Bounded, single-store source adapters. Called by explicit jobs, never by GET.

No source completeness or attribution contract is inferred from existing rows.
The caller owns the Portal transaction; this module never commits or runs DDL.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from .operating import AD_SCOPES, DOMAIN_METRICS, INTEGER_METRICS, as_date, days, decimal, numeric, timestamp
from .operating_models import OperatingDaily, OperatingSnapshot

MAX_REFRESH_DAYS = 90
MAX_CANDIDATES = 1000
UTC = timezone.utc


@dataclass(frozen=True)
class SourceContract:
    """Only scheduler-side, reviewed source evidence may supply these values."""
    version: str = "observed-v1"
    timezone: str | None = None
    date_basis: str = "SOURCE_BUSINESS_DATE"
    attribution_window_days: int | None = None
    complete_dates: frozenset[date] = field(default_factory=frozenset)
    zero_dates: frozenset[date] = field(default_factory=frozenset)
    final_through: date | None = None
    evidence: str | None = None

    def __post_init__(self):
        if (self.complete_dates or self.zero_dates or self.final_through) and not self.evidence:
            raise ValueError("完整性、零业务日及最终值必须有源端核验依据")
        if not self.zero_dates <= self.complete_dates:
            raise ValueError("确认零业务日必须属于已确认完整日期")
        if self.attribution_window_days is not None and self.attribution_window_days <= 0:
            raise ValueError("归因窗口须为正数；采集回补天数不能代入")
        if self.timezone:
            from zoneinfo import ZoneInfo
            ZoneInfo(self.timezone)


def _validate_range(first, last):
    if not isinstance(first, date) or not isinstance(last, date) or first > last or (last - first).days >= MAX_REFRESH_DAYS:
        raise ValueError("单次来源刷新只允许1至90日")


def _read(conn, sql, params):
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def _invalid_number_sql(conn, column, *, integer=False):
    
    
    if conn.dialect.name == "mysql":
        pattern = "^-?[0-9]+([.]0+)?$" if integer else "^-?[0-9]+([.][0-9]+)?$"
        return f"{column} IS NULL OR TRIM({column}) NOT REGEXP '{pattern}'"
    if conn.dialect.name == "sqlite":
        integral = f" OR {column} != CAST({column} AS INTEGER)" if integer else ""
        return f"{column} IS NULL OR TYPEOF({column}) NOT IN ('integer','real'){integral}"
    return f"{column} IS NULL"


def resolve_shop(conn, profile):
    """Resolve the stable SID, never fuzzy-match a display name or share rows across sites."""
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    sid = str(profile.sid)
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid, Shop_Name, Currency, marketplace_id
        FROM amz_shop_list WHERE sid=:sid LIMIT 2""", {"sid": int(sid) if sid.isdigit() else sid})
    if len(rows) != 1 or not isinstance(rows[0]["Shop_Name"], str) or not rows[0]["Shop_Name"].strip():
        raise ValueError("IDENTITY_AMBIGUOUS")
    row = rows[0]
    if profile.marketplace_id and str(row["marketplace_id"] or "") != profile.marketplace_id:
        raise ValueError("MARKETPLACE_MISMATCH")
    
    
    
    names = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid
        FROM amz_shop_list WHERE LOWER(TRIM(Shop_Name))=LOWER(TRIM(:shop)) LIMIT 2""",
                  {"shop": row["Shop_Name"]})
    if len(names) != 1 or str(names[0]["sid"]) != str(row["sid"]):
        raise ValueError("SHOP_NAME_AMBIGUOUS")
    return row


def read_sales(conn, profile, first, last):
    _validate_range(first, last)
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    
    
    invalid_units = _invalid_number_sql(conn, "Sales", integer=True)
    invalid_revenue = _invalid_number_sql(conn, "Revenue")
    return _read(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ DATE(order_time) AS day,
        currency, SUM(Sales) AS units, SUM(Revenue) AS revenue,
        SUM(CASE WHEN {invalid_units} THEN 1 ELSE 0 END) AS missing_units,
        SUM(CASE WHEN {invalid_revenue} THEN 1 ELSE 0 END) AS missing_revenue
        FROM sale_all WHERE sid=:sid AND order_time>=:first AND order_time<:end
        GROUP BY DATE(order_time), currency LIMIT 1001""",
                 {"sid": str(profile.sid), "first": first.isoformat(), "end": (last + timedelta(days=1)).isoformat()})


def read_sp_ads(conn, profile, first, last):
    _validate_range(first, last)
    shop = resolve_shop(conn, profile)
    
    
    columns = {column["name"] for column in inspect(conn).get_columns("sp_report_daily")}
    if not {"cost", "sales", "orders", "units"} <= columns:
        raise ValueError("AD_SOURCE_SCHEMA_MISMATCH")
    invalid = {key: _invalid_number_sql(conn, key, integer=key in INTEGER_METRICS)
               for key in ("cost", "sales", "orders", "units", "impressions", "clicks") if key in columns}
    traffic = []
    for key in ("impressions", "clicks"):
        if key in columns:
            traffic.append(f"SUM({key}) AS {key}, SUM(CASE WHEN {invalid[key]} THEN 1 ELSE 0 END) AS missing_{key}")
        else:
            traffic.append(f"NULL AS {key}, 1 AS missing_{key}")
    product_filter = "AND product='SP'" if "product" in columns else ""
    rows = _read(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ report_date AS day,
        SUM(cost) AS cost, SUM(sales) AS attributed_sales, SUM(orders) AS orders, SUM(units) AS units,
        SUM(CASE WHEN {invalid['cost']} THEN 1 ELSE 0 END) AS missing_cost,
        SUM(CASE WHEN {invalid['sales']} THEN 1 ELSE 0 END) AS missing_attributed_sales,
        SUM(CASE WHEN {invalid['orders']} THEN 1 ELSE 0 END) AS missing_orders,
        SUM(CASE WHEN {invalid['units']} THEN 1 ELSE 0 END) AS missing_units,
        {', '.join(traffic)}
        FROM sp_report_daily WHERE shop_name=:shop AND entity_level='商品广告'
          {product_filter}
          AND report_date>=:first AND report_date<=:last
        GROUP BY report_date LIMIT 91""",
                 {"shop": shop["Shop_Name"], "first": first.isoformat(), "last": last.isoformat()})
    currency = str(shop["Currency"] or "").strip().upper() or None
    if profile.currency and currency and currency != profile.currency:
        raise ValueError("CURRENCY_MISMATCH")
    for row in rows:
        row["currency"] = currency
    return rows


def source_days(raw, domain, first, last, contract=None, now=None):
    contract = contract or SourceContract()
    now = timestamp(now or datetime.now(UTC))
    fields = DOMAIN_METRICS[domain]
    grouped = {}
    for row in raw:
        day = as_date(row.get("day"))
        if day is None or not first <= day <= last:
            raise ValueError("SOURCE_DATE_INVALID")
        grouped.setdefault(day, []).append(row)
    result = []
    for day in days(first, last):
        rows = grouped.get(day, [])
        currencies = {str(row.get("currency") or "").strip().upper() or None for row in rows}
        ambiguous = len(rows) > 1 or len(currencies) > 1
        row = rows[0] if len(rows) == 1 else {}
        metrics = {}
        for key in fields:
            number = numeric(row.get(key), key in INTEGER_METRICS)
            metrics[key] = None if ambiguous or row.get(f"missing_{key}") else number
            if not rows and day in contract.zero_dates:
                metrics[key] = 0 if key in INTEGER_METRICS else "0"
        known = bool(rows) or day in contract.zero_dates
        complete_values = all(v is not None for v in metrics.values())
        result.append({"date": day, "domain": domain, "source_version": contract.version,
                       "metrics": metrics, "currency": next(iter(currencies)) if len(currencies) == 1 else None,
                       "quality": "ERROR" if ambiguous else "OK" if known and complete_values else "MISSING",
                       "coverage_status": "VERIFIED" if known and complete_values and day in contract.complete_dates
                           else "OBSERVED" if known else "UNKNOWN",
                       "source": "sale_all" if domain == "sales" else "sp_report_daily",
                       "scope": "STORE" if domain == "sales" else "SP_PRODUCT", "source_as_of": None,
                       "synced_at": now, "date_basis": contract.date_basis, "timezone": contract.timezone,
                       "timezone_status": "VERIFIED" if contract.timezone else "UNVERIFIED",
                       "attribution_window_days": contract.attribution_window_days if domain == "sp_ads" else None,
                       "maturity_status": "FINAL" if contract.final_through and day <= contract.final_through
                           else "PROVISIONAL" if domain == "sp_ads" and known else "UNKNOWN",
                       "error_code": "CURRENCY_MISMATCH" if ambiguous else None if known else "NO_DATA"})
    return result


def save_daily_rows(db, profile_id, rows):
    """Atomic per-profile update; failed/empty advertising reads retain prior observations."""
    from .models import StoreProfile
    if not db.query(StoreProfile).filter(StoreProfile.id == profile_id).with_for_update().first():
        raise ValueError("PROFILE_NOT_FOUND")
    versions = {(row["domain"], row["source_version"]) for row in rows}
    if len({domain for domain, _ in versions}) != len(versions):
        raise ValueError("同一数据域只能有一个当前来源版本")
    protected = {}
    for data in rows:
        if data["domain"] not in AD_SCOPES.values() or data.get("quality") == "OK":
            continue
        prior = db.query(OperatingDaily).filter_by(profile_id=profile_id, date=data["date"],
            domain=data["domain"], is_current=True).first()
        if prior is not None and any(value is not None for value in (prior.metrics or {}).values()):
            
            
            prior.quality = "ERROR"
            prior.coverage_status = "UNKNOWN"
            prior.error_code = data.get("error_code") or "SOURCE_INCOMPLETE"
            protected[(data["domain"], data["date"])] = prior
    protected_ids = [row.id for row in protected.values()]
    for domain, version in versions:
        if domain in AD_SCOPES.values() and not any(row["domain"] == domain and row.get("quality") == "OK" for row in rows):
            continue
        query = db.query(OperatingDaily).filter(OperatingDaily.profile_id == profile_id,
            OperatingDaily.domain == domain, OperatingDaily.source_version != version)
        if protected_ids:
            query = query.filter(OperatingDaily.id.notin_(protected_ids))
        query.update(
                {OperatingDaily.is_current: False}, synchronize_session=False)
    for data in rows:
        if (data["domain"], data["date"]) in protected:
            continue
        row = db.query(OperatingDaily).filter_by(profile_id=profile_id, date=data["date"],
            domain=data["domain"], source_version=data["source_version"]).first()
        if row is None:
            row = OperatingDaily(profile_id=profile_id, **data)
            db.add(row)
        else:
            for key, item in data.items():
                setattr(row, key, item)
        row.is_current = True
    db.flush()
    return len(protected)


def refresh_operating_data(db, profile, source_connection, first, last, *, domains=("sales", "sp_ads"), contracts=None, now=None):
    """Single-store explicit job entry point. Errors remain per-domain and do not invent values."""
    _validate_range(first, last)
    if not domains or set(domains) - {"sales", "sp_ads"}:
        raise ValueError("仅支持sales/sp_ads来源")
    contracts = contracts or {}
    outcomes = {}
    for domain in domains:
        try:
            raw = (read_sales if domain == "sales" else read_sp_ads)(source_connection, profile, first, last)
            if len(raw) > 1000:
                raise ValueError("SOURCE_ROW_LIMIT")
            rows = source_days(raw, domain, first, last, contracts.get(domain), now)
        except (SQLAlchemyError, ValueError) as exc:
            
            code = str(exc) if isinstance(exc, ValueError) and str(exc).isupper() and len(str(exc)) < 80 else "SOURCE_UNAVAILABLE"
            db.query(OperatingDaily).filter(OperatingDaily.profile_id == profile.id,
                OperatingDaily.domain == domain, OperatingDaily.is_current.is_(True),
                OperatingDaily.date.between(first, last)).update(
                    {OperatingDaily.quality: "ERROR", OperatingDaily.error_code: code}, synchronize_session=False)
            outcomes[domain] = {"status": "ERROR", "error_code": code}
        else:
            
            preserved = save_daily_rows(db, profile.id, rows)
            outcomes[domain] = {"status": "VERIFIED" if all(r["coverage_status"] == "VERIFIED" for r in rows)
                               else "OBSERVED", "days": len(rows), "preserved_days": preserved,
                               "missing_days": sum(row["quality"] != "OK" for row in rows)}
    return {"profile_id": profile.id, "from": first.isoformat(), "to": last.isoformat(), "domains": outcomes}


def read_listing_candidates(conn, profile, first, last):
    """Current directory dates are candidates only; do not emit verified creation events."""
    _validate_range(first, last)
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ seller_sku, asin, listing_date
        FROM listing WHERE sid=:sid AND listing_date>=:first AND listing_date<=:last
        ORDER BY listing_date, seller_sku, asin LIMIT 1001""",
                 {"sid": str(profile.sid), "first": first.isoformat(), "last": last.isoformat()})
    if len(rows) > MAX_CANDIDATES:
        raise ValueError("SOURCE_ROW_LIMIT")
    return [{"source": "listing", "source_event_id": None, "profile_id": profile.id,
             "type": "LISTING_CREATED", "occurred_date": iso_day,
             "date_precision": "DAY" if iso_day else "UNKNOWN", "source_timezone": None,
             "evidence_status": "PENDING", "quantity": 1, "unit": "链接",
             "payload": {"seller_sku": row["seller_sku"], "asin": row["asin"],
                         "reason": "目录上架日期候选，尚未证明首次成功创建；初始化只建基线"}}
            for row in rows if (iso_day := as_date(row["listing_date"])) is not None]


SNAPSHOT_SCOPES = {
    "listing_count": ("listing", "本站当前目录非删除Seller SKU，区分大小写，包含父体"),
    "fba_available": ("fba", "本站SID，按Warehouse/MSKU/FNSKU物理池去重；不跨站累加"),
    "erp_authorization": ("amz_shop_list.Store_status", "本站SID对应的ERP授权状态原文；不代表Amazon账号状态或内部阶段"),
    "fba_in_transit": ("fba", "本站SID已发在途+入库中，不含计划入库"),
    "fba_unsellable": ("fba", "本站SID当前不可售库存"),
    "local_available": ("listing+cangku", "当前Listing SKU的本店专属本地库存，不含公共0，不代表无Listing商品库存"),
    "balance": ("amz_shop_balance", "店铺余额历史留档，非实时可提现金额"),
    "operating_expenses": ("margin", "订单利润表记录的原币成本和费用分项，非申请额、付款或最终结算"),
}


def _empty_snapshot():
    return {key: {"value": None, "quality": "MISSING", "source": source, "scope": scope,
                  "source_as_of": None, "synced_at": None, "coverage_status": "UNKNOWN", "error_code": "NO_DATA"}
            for key, (source, scope) in SNAPSHOT_SCOPES.items()}


def read_listing_snapshot(conn, profile):
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    
    
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ seller_sku
        FROM listing WHERE sid=:sid AND (is_delete IS NULL OR is_delete IN ('0','')) LIMIT 50001""",
                 {"sid": str(profile.sid)})
    if len(rows) > 50000:
        raise ValueError("SOURCE_ROW_LIMIT")
    if not rows:
        return None, "NO_DATA"
    if any(not isinstance(row["seller_sku"], str) or not row["seller_sku"].strip() for row in rows):
        return None, "OFFER_IDENTITY_MISSING"
    return len({row["seller_sku"] for row in rows}), None


def fba_pool_key(row):
    warehouse, sku, fnsku = (row[name] for name in ("Warehouse", "MSKU", "FNSKU"))
    if not all(isinstance(v, str) and v.strip() for v in (warehouse, sku, row["ASIN"])):
        return None
    if isinstance(fnsku, str) and fnsku.strip():
        return warehouse, sku, fnsku
    
    fields = ("FBA_Available", "In_Transit_Standard", "In_Stocking", "Planned_Stock_In", "Unsellable")
    if (fnsku is None or isinstance(fnsku, str)) and all(decimal(row[field]) == 0 for field in fields):
        return warehouse, sku, ""
    return None


def read_fba_snapshot(conn, profile):
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    
    
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ ASIN, Warehouse, MSKU, FNSKU,
        FBA_Available, In_Transit_Standard, In_Stocking, Planned_Stock_In, Unsellable
        FROM fba WHERE sid=:sid LIMIT 50001""", {"sid": str(profile.sid)})
    if len(rows) > 50000:
        raise ValueError("SOURCE_ROW_LIMIT")
    if not rows:
        return None, "NO_DATA"
    pools = {}
    for row in rows:
        physical = fba_pool_key(row)
        if physical is None:
            return None, "INVENTORY_IDENTITY_MISSING"
        quantity = decimal(row["FBA_Available"])
        if quantity is None or quantity < 0 or quantity != quantity.to_integral_value():
            return None, "INVENTORY_QUANTITY_INVALID"
        entry = (row["ASIN"], int(quantity))
        if physical in pools and pools[physical] != entry:
            return None, "INVENTORY_POOL_CONFLICT"
        pools[physical] = entry
    return sum(item[1] for item in pools.values()), None


def read_erp_authorization(conn, profile):
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    sid = str(profile.sid)
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ Store_status, marketplace_id
        FROM amz_shop_list WHERE sid=:sid LIMIT 2""", {"sid": int(sid) if sid.isdigit() else sid})
    if len(rows) != 1:
        raise ValueError("IDENTITY_AMBIGUOUS")
    if profile.marketplace_id and str(rows[0]["marketplace_id"] or "") != profile.marketplace_id:
        raise ValueError("MARKETPLACE_MISMATCH")
    status = rows[0]["Store_status"]
    if not isinstance(status, str) or not status.strip():
        return None, "STATUS_UNAVAILABLE"
    return status, None


def refresh_shop_snapshot(db, profile, source_connection, *, now=None):
    """Explicit bounded refresh of current facts. Caller owns the transaction and ACL."""
    from .models import StoreProfile
    now = timestamp(now or datetime.now(UTC))
    previous = db.get(OperatingSnapshot, profile.id)
    metrics = _empty_snapshot()
    
    for key in ("fba_in_transit", "fba_unsellable", "local_available", "balance", "operating_expenses"):
        if previous and key in (previous.metrics or {}):
            metrics[key].update(previous.metrics[key])
    for key, reader in (("listing_count", read_listing_snapshot), ("fba_available", read_fba_snapshot),
                        ("erp_authorization", read_erp_authorization)):
        try:
            number, error = reader(source_connection, profile)
            metrics[key].update(value=number, quality="OK" if error is None else "MISSING",
                                coverage_status="OBSERVED" if number is not None else "UNKNOWN",
                                synced_at=now.isoformat(), error_code=error)
        except (SQLAlchemyError, ValueError) as exc:
            code = str(exc) if isinstance(exc, ValueError) and str(exc).isupper() and len(str(exc)) < 80 else "SOURCE_UNAVAILABLE"
            
            metrics[key].update((previous.metrics or {}).get(key, {}) if previous else {})
            metrics[key].update(quality="ERROR", error_code=code)
    if not db.query(StoreProfile).filter(StoreProfile.id == profile.id).with_for_update().first():
        raise ValueError("PROFILE_NOT_FOUND")
    record = previous or OperatingSnapshot(profile_id=profile.id)
    record.metrics = metrics
    record.synced_at = now
    record.source_as_of = None  
    record.quality = "OK" if all(metrics[key]["quality"] == "OK" for key in
                                 ("listing_count", "fba_available", "erp_authorization")) else "MISSING"
    record.error_code = None if record.quality == "OK" else "PARTIAL_SOURCES"
    db.add(record)
    db.flush()
    return {"profile_id": profile.id, "summary": {key: metrics[key] for key in
            ("listing_count", "fba_available", "erp_authorization")}, "status": record.quality}


def snapshot_map(db, profile_ids, *, now=None):
    """Batch read for an already-authorized page of profiles; no source calls or writes."""
    ids = list(dict.fromkeys(profile_ids))
    if len(ids) > 1000:
        raise ValueError("最多批量读取1000家已授权店铺摘要")
    result = {profile_id: _empty_snapshot() for profile_id in ids}
    if not ids:
        return result
    now = timestamp(now or datetime.now(UTC))
    for record in db.query(OperatingSnapshot).filter(OperatingSnapshot.profile_id.in_(ids)).all():
        summary = _empty_snapshot()
        for key in summary:
            summary[key].update((record.metrics or {}).get(key, {}))
            synced = timestamp(summary[key].get("synced_at"))
            if summary[key]["quality"] == "OK" and synced and now - synced > timedelta(hours=24):
                summary[key]["quality"] = "STALE"
                summary[key]["error_code"] = "SNAPSHOT_STALE"
        result[record.profile_id] = summary
    return result


def shop_snapshot(db, profile_id, *, now=None):
    return snapshot_map(db, [profile_id], now=now)[profile_id]
