"""Actual portal Listing operations; a successful SUBMIT is not first creation."""
from datetime import datetime, time, timedelta

from .inventory_history import (
    history_index_hint, history_summary, source_datetime, validate_history_range,
)
from .sources import _read

MAX_OPERATION_ROWS = 50000
LISTING_HISTORY_SCOPE = "本店门户Listing操作日志；仅覆盖本系统留存操作，不含站外操作；提交成功不代表首次创建或非父体"


def read_listing_history(conn, profile, first, last):
    validate_history_range(first, last)
    sid = str(profile.sid or "")
    if not sid.isdigit() or not profile.marketplace_id or not profile.seller_id:
        raise ValueError("IDENTITY_UNBOUND")
    
    shops = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,sid,marketplace_id
        FROM amz_shop_list WHERE sid=:sid LIMIT 2""", {"sid": int(sid)})
    if (len(shops) != 1 or shops[0]["marketplace_id"] != profile.marketplace_id
            or (profile.business_row_id and str(profile.business_row_id) != str(shops[0]["id"]))):
        raise ValueError("BUSINESS_ID_MISMATCH")
    hint = history_index_hint(conn, "amazon_listing_submission_events", (("shop_id", "created_at"),),
                              "LISTING_HISTORY_INDEX_REQUIRED")
    rows = _read(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */
        id,sid,marketplace_id,seller_id,sku,asin,status,operation,ok,created_at
        FROM amazon_listing_submission_events{hint}
        WHERE shop_id=:shop AND created_at>=:first AND created_at<:end LIMIT :limit""",
        {"shop": shops[0]["id"], "first": datetime.combine(first, time.min),
         "end": datetime.combine(last + timedelta(days=1), time.min), "limit": MAX_OPERATION_ROWS + 1})
    if len(rows) > MAX_OPERATION_ROWS:
        raise ValueError("SOURCE_ROW_LIMIT")
    records = {}
    for row in rows:
        if ((row["sid"] not in (None, "") and str(row["sid"]) != sid) or row["marketplace_id"] != profile.marketplace_id
                or row["seller_id"] != profile.seller_id):
            raise ValueError("LISTING_HISTORY_IDENTITY_MISMATCH")
        if not row["id"] or not isinstance(row["sku"], str) or not row["sku"].strip():
            raise ValueError("OFFER_IDENTITY_MISSING")
        created = source_datetime(row["created_at"])
        if not first <= created.date() <= last:
            raise ValueError("SOURCE_DATE_MISMATCH")
        item = {"record_key": str(row["id"]), "record_date": created.date(), "payload": {
            "seller_sku": row["sku"], "asin": row["asin"], "operation": row["operation"],
            "source_status": row["status"], "operation_succeeded":
                True if row["ok"] in (1, "1") else False if row["ok"] in (0, "0") else None,
            "source_created_at": created.isoformat(), "source_timezone": None,
            "first_creation": None, "is_parent": None,
            "identity_basis": "SID_SHOP_SELLER_MARKETPLACE" if row["sid"] else "SHOP_SELLER_MARKETPLACE",
        }}
        key = item["record_key"]
        if key in records and records[key] != item:
            raise ValueError("LISTING_OPERATION_CONFLICT")
        records[key] = item
    result = sorted(records.values(), key=lambda item: (item["payload"]["source_created_at"], item["record_key"]))
    return result, history_summary("listing_history", "amazon_listing_submission_events", LISTING_HISTORY_SCOPE,
        first, last, [row["record_date"] for row in result], record_count=len(result))
