"""Bounded FBA observations, never reconstructed from the current inventory.

The source has no verified complete-batch marker. A day's values are the sum of
each physical pool's last observed row *on that source date*, not an asserted
complete closing balance. Readers do not open connections, write or commit.
"""
from datetime import date, datetime, time, timedelta

from sqlalchemy import Integer, String, inspect

from .operating import days, decimal
from .sources import _read, fba_pool_key

MAX_HISTORY_DAYS = 7
MAX_HISTORY_ROWS = 50000
INVENTORY_HISTORY_SCOPE = "本站FBA历史源日内各物理池最后一次观察；无完整批次凭据，不代表完整日终库存；缺日不补零"


def validate_history_range(first, last):
    if (type(first) is not date or type(last) is not date or first > last
            or (last - first).days >= MAX_HISTORY_DAYS):
        raise ValueError("HISTORY_SEGMENT_LIMIT")


def source_datetime(value):
    try:
        result = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        
        if result.tzinfo is not None:
            raise ValueError("SOURCE_TIMEZONE_UNEXPECTED")
        return result
    except (TypeError, ValueError):
        raise ValueError("SOURCE_TIME_INVALID") from None


def history_summary(domain, source, scope, first, last, observed, *, record_count):
    observed = sorted(set(observed))
    return {domain: {
        "value": None, "quality": "PARTIAL" if observed else "MISSING",
        "coverage_status": "OBSERVED" if observed else "NO_DATA",
        "source": source, "scope": scope, "error_code": None if observed else "NO_DATA",
        "source_as_of": None, "synced_at": None, "source_timezone": None,
        "date_basis": "SOURCE_DATE", "scope_complete": False,
        "requested_from": first.isoformat(), "requested_to": last.isoformat(),
        "observed_days": [day.isoformat() for day in observed],
        "empty_days": [day.isoformat() for day in days(first, last) if day not in observed],
        "record_count": record_count,
    }}


def history_index_hint(conn, table, prefixes, error):
    """Require a bounded access path and force it on MySQL, never cast a key."""
    indexes = inspect(conn).get_indexes(table)
    chosen = next((item for prefix in prefixes for item in indexes
        if tuple(str(col).lower() for col in item["column_names"][:len(prefix)]) == prefix), None)
    if not chosen:
        raise ValueError(error)
    if conn.dialect.name == "mysql":
        return " FORCE INDEX (" + conn.dialect.identifier_preparer.quote(chosen["name"]) + ")"
    return ""


def _sid_parameter(conn, profile):
    sid = str(profile.sid or "")
    if not sid:
        raise ValueError("IDENTITY_UNBOUND")
    column = next((col for col in inspect(conn).get_columns("fba_history") if col["name"].lower() == "sid"), None)
    
    
    if column and isinstance(column["type"], Integer) and sid.isdigit():
        return int(sid)
    if column and isinstance(column["type"], String):
        return sid
    raise ValueError("INVENTORY_HISTORY_SID_TYPE_INVALID")


def _quantity(value):
    number = decimal(value)
    return int(number) if number is not None and number >= 0 and number == number.to_integral_value() else None


def _sum_known(values):
    values = list(values)
    return sum(values) if values and all(value is not None for value in values) else None


def read_inventory_history(conn, profile, first, last):
    validate_history_range(first, last)
    sid = _sid_parameter(conn, profile)
    hint = history_index_hint(conn, "fba_history", (("sid", "time"), ("time",)), "INVENTORY_HISTORY_INDEX_REQUIRED")
    records, row_count = [], 0
    for day in days(first, last):
        rows = _read(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ `time`,
            warehouse AS Warehouse, asin AS ASIN, msku AS MSKU, fnsku AS FNSKU,
            fba_available AS FBA_Available, in_transit_standard AS In_Transit_Standard,
            in_stocking AS In_Stocking, planned_stock_in AS Planned_Stock_In, unsellable AS Unsellable
            FROM fba_history{hint} WHERE sid=:sid AND `time`>=:first AND `time`<:end LIMIT :limit""",
            {"sid": sid, "first": datetime.combine(day, time.min),
             "end": datetime.combine(day + timedelta(days=1), time.min),
             "limit": MAX_HISTORY_ROWS - row_count + 1})
        row_count += len(rows)
        if row_count > MAX_HISTORY_ROWS:
            raise ValueError("SOURCE_ROW_LIMIT")
        pools = {}
        for row in rows:
            observed = source_datetime(row["time"])
            if observed.date() != day:
                raise ValueError("SOURCE_DATE_MISMATCH")
            identity = fba_pool_key(row)
            if identity is None:
                raise ValueError("INVENTORY_IDENTITY_MISSING")
            item = (row["ASIN"], *(_quantity(row[col]) for col in
                ("FBA_Available", "In_Transit_Standard", "In_Stocking", "Unsellable")))
            previous = pools.get(identity)
            if previous and previous[0] == observed and previous[1] != item:
                pools[identity] = (observed, previous[1], True)
            if previous is None or previous[0] < observed:
                pools[identity] = (observed, item, False)
        if not pools:
            continue
        if any(pool[2] for pool in pools.values()):
            raise ValueError("INVENTORY_POOL_CONFLICT")
        stamps = [pool[0] for pool in pools.values()]
        items = [pool[1] for pool in pools.values()]
        records.append({"record_key": day.isoformat(), "record_date": day, "payload": {
            "observed_available": _sum_known(item[1] for item in items),
            "observed_in_transit": _sum_known(_sum_known((item[2], item[3])) for item in items),
            "observed_unsellable": _sum_known(item[4] for item in items),
            "pool_count": len(pools), "first_observed_at": min(stamps).isoformat(),
            "last_observed_at": max(stamps).isoformat(), "source_timezone": None,
            "scope_complete": False, "coverage_status": "OBSERVED",
        }})
    return records, history_summary("inventory_history", "fba_history", INVENTORY_HISTORY_SCOPE,
        first, last, [row["record_date"] for row in records], record_count=len(records))
