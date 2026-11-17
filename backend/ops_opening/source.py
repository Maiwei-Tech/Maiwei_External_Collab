"""Read-only source observations, not verified performance credits."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import logging
import re
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, inspect, text
from auth.models import User, UserAlias

log = logging.getLogger(__name__)
ZONE = ZoneInfo("Asia/Shanghai")
MAX_RECORDS = 5000


CONFIRMED_NAME_OWNERS = {"演示人员007": (57, 132)}


def name_directory(db):
    names = defaultdict(set)
    users = {uid: (name, active) for uid, name, active in
             db.query(User.id, User.full_name, User.is_active).all()}
    for uid, (name, _) in users.items():
        if name and name.strip():
            names[name.strip().casefold()].add(uid)
    for uid, name in db.query(UserAlias.user_id, UserAlias.alias).all():
        if name and name.strip():
            names[name.strip().casefold()].add(uid)
    return users, names


def unique_names(db, employee_ids, *, directory=None):
    users, names = name_directory(db) if directory is None else directory
    result = {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1 and next(iter(ids)) in employee_ids}
    for name, (owner_id, conflicting_id) in CONFIRMED_NAME_OWNERS.items():
        if owner_id not in employee_ids or conflicting_id in employee_ids:
            continue
        if names.get(name) != {owner_id, conflicting_id}:
            continue
        owner_name, owner_active = users.get(owner_id, (None, False))
        conflict_name, conflict_active = users.get(conflicting_id, (None, True))
        if (str(owner_name or "").strip().casefold() == name
                and str(conflict_name or "").strip().casefold() == name
                and owner_active and not conflict_active):
            result[name] = owner_id
    return result


def safe_image(value):
    value = str(value or "").strip()
    try:
        parsed = urlparse(value)
    except ValueError:
        return ""
    return value if parsed.scheme in {"https", "http"} and parsed.netloc else ""


def selection_date(materials, today):
    if materials.get("entry_mode") != "direct":
        return None
    if materials.get("requirements_type") not in (None, "NULL", "OBJECT"):
        raise ValueError("invalid source requirements")
    if materials.get("date_type") in (None, "NULL"):
        return None
    value = materials.get("selection_date")
    if materials.get("date_type") != "STRING" or not isinstance(value, str):
        raise ValueError("invalid selection date")
    if not value.strip():
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid selection date")
    selected = date.fromisoformat(value)
    if selected > today:
        raise ValueError("future selection date")
    return selected


def sku_key(value):
    
    return str(value).strip().casefold()


def confirmation_date(materials, today):
    if materials.get("entry_mode") != "direct" or materials.get("confirmation_type") in (None, "NULL"):
        return None
    value = materials.get("confirmed_at")
    if materials["confirmation_type"] != "STRING" or not isinstance(value, str):
        raise ValueError("invalid direct confirmation time")
    if not value.strip():
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?", value):
        raise ValueError("invalid direct confirmation time")
    confirmed = datetime.fromisoformat(value)
    confirmed = confirmed.replace(tzinfo=ZONE) if confirmed.tzinfo is None else confirmed.astimezone(ZONE)
    if confirmed.date() > today:
        raise ValueError("future direct confirmation time")
    return confirmed.date()


def read_dated_rows(conn, names, first, until, today, limit, *, display):
    """Creation dates plus dated direct imports, with effective dates and their basis."""
    start = int(datetime.combine(first, time.min, ZONE).timestamp())
    end = int(datetime.combine(until, time.min, ZONE).timestamp())
    display_columns = ", pic_url, product_name, updated_at" if display else ""
    statement = text(f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ id, sku, product_developer, create_time{display_columns}
                   FROM productList
                   WHERE create_time >= :start AND create_time < :end
                     AND sku LIKE '%PH%' AND sku NOT LIKE '%-%'
                     AND LOWER(TRIM(product_developer)) IN :names
                   ORDER BY create_time, id LIMIT :max_rows""").bindparams(bindparam("names", expanding=True))
    rows = conn.execute(statement, {"start": start, "end": end, "names": sorted(names), "max_rows": limit + 1}).mappings().all()
    if len(rows) > limit:
        raise ValueError("source range too large")
    
    
    supplement_columns = ", p.pic_url, p.product_name, p.updated_at" if display else ""
    supplement = text(f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ p.id, p.sku,
                                p.product_developer, p.create_time{supplement_columns}
                         FROM listing_product_master m
                         JOIN productList p ON p.sku = m.sku
                         WHERE JSON_UNQUOTE(JSON_EXTRACT(m.source_json,
                                 '$.sourcing_materials.entry_mode')) = 'direct'
                           AND ((JSON_UNQUOTE(JSON_EXTRACT(m.source_json,
                                  '$.sourcing_materials.requirements.selection_date')) >= :week_start
                             AND JSON_UNQUOTE(JSON_EXTRACT(m.source_json,
                                  '$.sourcing_materials.requirements.selection_date')) < :week_end)
                            OR (SUBSTR(JSON_UNQUOTE(JSON_EXTRACT(m.source_json,
                                  '$.sourcing_materials.confirmed_at')), 1, 10) >= :confirmation_start
                             AND SUBSTR(JSON_UNQUOTE(JSON_EXTRACT(m.source_json,
                                  '$.sourcing_materials.confirmed_at')), 1, 10) < :confirmation_end))
                           AND p.sku LIKE '%PH%' AND p.sku NOT LIKE '%-%'
                           AND LOWER(TRIM(p.product_developer)) IN :names
                         ORDER BY p.create_time, p.id LIMIT :max_rows""").bindparams(bindparam("names", expanding=True))
    extra = conn.execute(supplement, {"week_start": first.isoformat(),
        "week_end": until.isoformat(),
        
        "confirmation_start": (first - timedelta(days=1)).isoformat(),
        "confirmation_end": (until + timedelta(days=1)).isoformat(),
        "names": sorted(names), "max_rows": limit + 1}).mappings().all()
    rows = list({row["id"]: row for row in [*rows, *extra]}.values())
    if len(extra) > limit or len(rows) > limit:
        raise ValueError("source range too large")
    rows.sort(key=lambda row: (row["create_time"], row["id"]))
    skus = list({r["sku"] for r in rows})
    dates = {}
    bases = {}
    if skus:
        metadata = text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,
                                 JSON_UNQUOTE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.entry_mode')) AS entry_mode,
                                 JSON_TYPE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.requirements')) AS requirements_type,
                                 JSON_TYPE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.requirements.selection_date')) AS date_type,
                                 JSON_UNQUOTE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.requirements.selection_date')) AS selection_date,
                                 JSON_TYPE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.confirmed_at')) AS confirmation_type,
                                 JSON_UNQUOTE(JSON_EXTRACT(source_json,
                                     '$.sourcing_materials.confirmed_at')) AS confirmed_at
                          FROM listing_product_master WHERE sku IN :skus
                          LIMIT :max_rows""").bindparams(bindparam("skus", expanding=True))
        for row in conn.execute(metadata, {"skus": skus, "max_rows": limit + 1}).mappings():
            key = sku_key(row["sku"])
            selected = selection_date(row, today)
            confirmed = confirmation_date(row, today) if selected is None else None
            dates[key] = selected or confirmed
            bases[key] = "selection_date" if selected else "direct_confirmed_at" if confirmed else "lingxing_created_at"
    return rows, dates, bases


def load_source_records(db, employee_ids, week_start, *, effective_start=None, effective_end=None):
    names = unique_names(db, employee_ids)
    now = datetime.now(ZONE)
    result = {"status": "records_only", "message": "按唯一姓名/别名或已核实身份映射匹配的领星新建铺货 SKU，仅作源记录核对，非审核通过或绩效结论",
              "queried_at": now.isoformat(), "latest_record_sync_at": None,
              "sync_status": "unverified", "matching": "unique_or_confirmed_name", "products": [],
              "unmatched_employee_ids": sorted(set(employee_ids) - set(names.values()))}
    if not names:
        return result
    try:
        from listing.db import get_db_engine
        engine = get_db_engine()
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            rows, dates, bases = read_dated_rows(conn, names, week_start, week_start + timedelta(days=7),
                                                 now.date(), MAX_RECORDS, display=True)
            skus = list({row["sku"] for row in rows})
            cycle_rows = {}
            if skus and inspect(conn).has_table("plc_timeline"):
                try:
                    query = text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku, opened_at, copy_done_at, artwork_done_at,
                                           stage, computed_at FROM plc_timeline WHERE sku IN :skus""").bindparams(bindparam("skus", expanding=True))
                    cycle_rows = {r["sku"]: dict(r) for r in conn.execute(query, {"skus": skus}).mappings()}
                except Exception:
                    log.warning("opening lifecycle source unavailable", exc_info=False)
            seen = set()
            latest = None
            for row in rows:
                employee_id = names.get(str(row["product_developer"] or "").strip().casefold())
                key = sku_key(row["sku"])
                if employee_id is None or key in seen:
                    continue
                
                
                if effective_start is None and effective_end is None:
                    seen.add(key)
                created = datetime.fromtimestamp(int(row["create_time"]), ZONE)
                if created > now:
                    continue
                work_date = dates.get(key) or created.date()
                basis = bases.get(key, "lingxing_created_at")
                if not week_start <= work_date < week_start + timedelta(days=7):
                    continue
                if effective_start is not None and work_date < effective_start:
                    continue
                if effective_end is not None and work_date > effective_end:
                    continue
                seen.add(key)
                synced = row["updated_at"]
                if synced and (latest is None or synced > latest):
                    latest = synced
                cycles = cycle_rows.get(row["sku"], {})
                result["products"].append({"source_id": str(row["id"]), "employee_id": employee_id,
                    "sku": row["sku"], "product_name": row["product_name"], "image_url": safe_image(row["pic_url"]),
                    "source_developer": row["product_developer"], "created_at": created.isoformat(),
                    "work_date": work_date.isoformat(), "selection_date": work_date.isoformat() if basis == "selection_date" else None,
                    "date_basis": basis,
                    "synced_at": synced.isoformat() if synced else None,
                    "cycle": {k: v.isoformat() if isinstance(v, datetime) else v for k, v in cycles.items() if k != "sku"}})
            result["latest_record_sync_at"] = latest.isoformat() if latest else None
            conn.rollback()
    except Exception:
        log.warning("opening product source unavailable", exc_info=False)
        result.update(status="unavailable", message="产品源暂不可用，不能据此判定零完成", products=[])
    return result
