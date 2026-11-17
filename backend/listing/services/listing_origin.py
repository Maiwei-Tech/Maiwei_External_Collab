"""Read-only source comparison using the confirmed operational classification."""
from __future__ import annotations

import logging
import os
from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from listing.constants import LISTING_SUBMISSION_EVENTS_TABLE, LINGXING_LISTING_TABLE, SHOPS_TABLE
from listing.services.bulk_build.store import ROW_TABLE as BULK_ROW_TABLE

logger = logging.getLogger(__name__)

SOURCE_LABELS = {
    "erp_submit": "ERP提交",
    "erp_edit": "ERP仅编辑",
    "amazon_backend": "未匹配 ERP 创建回执",
    "unknown": "来源不可判定",
}




FIRST_RECORDED_SUBMISSION_AT = "2026-05-22 09:52:09"
BULK_EVIDENCE_LIMIT = 10_000


def creation_activation() -> dict:
    configured = os.getenv("LISTING_CREATION_ENABLED_AT", "").strip()
    try:
        started = datetime.fromisoformat(configured or FIRST_RECORDED_SUBMISSION_AT)
        if started.tzinfo is not None:
            started = started.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    except ValueError:
        
        return {"status": "unavailable", "startAt": None, "startDate": None,
                "evidenceLabel": "统计起点配置无效", "precision": "day"}
    return {"status": "configured" if configured else "evidence_based",
            "startAt": started.isoformat(sep=" "), "startDate": started.date().isoformat(),
            "evidenceLabel": "配置的功能启用时间" if configured else "最早真实ERP提交记录",
            "precision": "day"}


def _business_today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _monthly_rows(activation: dict, daily: list[dict], today: date) -> list[dict]:
    if not activation.get("startDate"):
        return []
    start = date.fromisoformat(activation["startDate"])
    month = start.replace(day=1)
    current = today.replace(day=1)
    totals = defaultdict(Counter)
    bulk_totals = Counter()
    for row in daily:
        totals[row["date"][:7]].update(row["counts"])
        bulk_totals[row["date"][:7]] += row.get("bulkSubmittedCount", 0)
    rows = []
    while month <= current:
        key = month.strftime("%Y-%m")
        counts = {code: totals[key][code] for code in SOURCE_LABELS}
        rows.append({"month": key, "total": sum(counts.values()), "counts": counts,
                     "bulkSubmittedCount": bulk_totals[key],
                     "isPartial": (month == start.replace(day=1) and start.day != 1) or month == current,
                     "isCurrent": month == current})
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    return rows


def _identity(sid: Any, marketplace: Any, sku: Any) -> tuple[str, str, str]:
    
    return str(sid or "").strip(), str(marketplace or "").strip(), str(sku or "")


def classify_listing_origin(item: dict, events: list[dict], *, available: bool = True) -> dict:
    candidates = {"SUBMIT": [], "PATCH": []}
    identity = _identity(item.get("sid"), item.get("marketplaceId"), item.get("sellerSku"))
    for event in events:
        if not all(identity) or event.get("ok") not in (1, "1") or event.get("status") != "ACCEPTED":
            continue
        operation = event.get("operation")
        if operation not in candidates:
            continue
        event_sid = str(event.get("sid") or "").strip()
        if event_sid:
            if _identity(event_sid, event.get("marketplace_id"), event.get("sku")) != identity:
                continue
        elif not item.get("shopId") or str(event.get("shop_id")) != str(item["shopId"]):
            continue
        if (str(event.get("marketplace_id") or "") != identity[1]
                or str(event.get("sku") or "") != identity[2]):
            continue
        if (event.get("shop_id") and item.get("shopId")
                and str(event["shop_id"]) != str(item["shopId"])):
            continue
        if event.get("asin") and item.get("asin") and event["asin"] != item["asin"]:
            continue
        candidates[operation].append(event)
    operation = "SUBMIT" if candidates["SUBMIT"] else "PATCH" if candidates["PATCH"] else None
    source = "erp_submit" if operation == "SUBMIT" else "erp_edit" if operation else "amazon_backend"
    if not available or not all(identity):
        source, operation = "unknown", None
    evidence = None
    if operation:
        first = min(candidates[operation], key=lambda e: (str(e.get("created_at") or ""), e["id"]))
        evidence = {
            "eventId": first["id"],
            "operation": operation,
            "recordedAt": str(first["created_at"]) if first.get("created_at") else None,
            "submissionId": first.get("submission_id"),
            "acceptedCount": len(candidates[operation]),
        }
    notes = {
        "erp_submit": "匹配到本ERP真实提交且Amazon已接受的记录；提交可能是新建或整条更新，不能据此确认最初创建渠道。",
        "erp_edit": "仅匹配到本ERP已接受的编辑记录，未匹配到提交记录；不能据此判定为ERP创建。",
        "amazon_backend": "按业务口径：未匹配到本ERP已接受的单条或批量提交回执，也没有已接受的编辑记录；不能据此证明由Amazon后台手工创建。",
        "unknown": "店铺、站点或Seller SKU资料不完整，无法核对来源。",
    }
    return {
        "code": source,
        "label": SOURCE_LABELS[source],
        "note": notes[source] if available else "ERP历史记录暂时无法查询，不能判定创建渠道。",
        "evidence": evidence,
        "lookupStatus": "complete" if available else "unavailable",
    }


def _exact_sql(engine, left: str, right: str) -> str:
    binary_type = "BINARY" if engine.dialect.name == "mysql" else "BLOB"
    return f"CAST({left} AS {binary_type}) = CAST({right} AS {binary_type})"


def _source_sql(engine) -> str:
    def exact(left, right):
        return _exact_sql(engine, left, right)

    def accepted(operation):
        return f"""EXISTS (
            SELECT 1 FROM {LISTING_SUBMISSION_EVENTS_TABLE} e
            WHERE e.marketplace_id = s.marketplace_id AND e.sku = l.seller_sku
              AND {exact('e.marketplace_id', 'TRIM(s.marketplace_id)')}
              AND {exact('e.sku', 'l.seller_sku')}
              AND {exact('e.operation', repr(operation))}
              AND {exact('e.status', "'ACCEPTED'")} AND e.ok = 1
              AND ((TRIM(COALESCE(e.sid, '')) <> '' AND {exact('TRIM(e.sid)', 'TRIM(l.sid)')})
                   OR (TRIM(COALESCE(e.sid, '')) = '' AND e.shop_id = s.id))
              AND (e.shop_id IS NULL OR e.shop_id = 0 OR s.id IS NULL OR e.shop_id = s.id)
              AND (e.asin IS NULL OR LENGTH(e.asin) = 0 OR l.asin IS NULL OR LENGTH(TRIM(l.asin)) = 0
                   OR {exact('e.asin', 'TRIM(l.asin)')})
        )"""

    return f"""CASE
        WHEN COALESCE(TRIM(l.sid), '') = '' OR COALESCE(TRIM(s.marketplace_id), '') = ''
          OR LENGTH(COALESCE(l.seller_sku, '')) = 0 THEN 'unknown'
        WHEN {accepted('SUBMIT')} THEN 'erp_submit'
        WHEN {accepted('PATCH')} THEN 'erp_edit'
        ELSE 'amazon_backend' END"""


class _BulkEvidenceLimit(ValueError):
    pass


def _bulk_listing_evidence(engine, conn, *, where_sql: str, params: dict, expanding=()) -> dict:
    """Read only receipt fields, joining the caller's filtered catalog by indexed identity.

    Historical bulk rows may retain a real receipt absent from the event stream.
    Neither a done state, a preview nor a later catalog GET proves an ERP submission.
    No history is backfilled and bulk updated_at is not used as a submission time.
    """
    mysql = engine.dialect.name == "mysql"
    sid_type = "CHAR" if mysql else "TEXT"
    current_json = "CASE WHEN JSON_VALID(b.result_json) THEN b.result_json ELSE '{}' END"
    history_join = (f"JOIN JSON_TABLE({current_json}, '$.retryHistory[*]' "
                    "COLUMNS (previous_result JSON PATH '$.result')) h ON TRUE" if mysql else
                    f"JOIN JSON_EACH({current_json}, '$.retryHistory') h ON TRUE")
    previous = ("h.previous_result" if mysql else
                "JSON_EXTRACT(CASE WHEN JSON_VALID(h.value) THEN h.value ELSE '{}' END, '$.result')")
    history_json = f"CASE WHEN JSON_VALID({previous}) THEN {previous} ELSE '{{}}' END"
    selects = []
    sources = [(target, column, prefix, data, join)
               for data, join in ((current_json, ""), (history_json, history_join))
               for target, column, prefix in (("row", "msku", "$"), ("parent", "parent_msku", "$.parentSubmission"))]
    for target, sku_column, prefix, safe_json, history in sources:
        def value(key):
            extract = f"JSON_EXTRACT({safe_json}, '{prefix}.{key}')"
            return f"JSON_UNQUOTE({extract})" if mysql else extract

        def value_type(key):
            return (f"JSON_TYPE(JSON_EXTRACT({safe_json}, '{prefix}.{key}'))" if mysql
                    else f"JSON_TYPE({safe_json}, '{prefix}.{key}')")

        submitted_type = value_type("submitted")
        submitted = (f"{submitted_type} = 'BOOLEAN' AND {value('submitted')} = 'true'" if mysql
                     else f"{submitted_type} = 'true'")
        selects.append(f"""
            SELECT /*+ MAX_EXECUTION_TIME(5000) */ b.id AS bulk_row_id, b.batch_id,
                '{target}' AS receipt_target, l.sid, s.id AS shop_id, s.marketplace_id,
                l.seller_sku, l.asin, l.listing_date AS listing_day,
                {('b.asin' if target == 'row' else 'NULL')} AS row_asin,
                {value('msku')} AS receipt_msku, {value('asin')} AS receipt_asin,
                {value('submissionId')} AS submission_id, {_source_sql(engine)} AS source_code
            FROM {BULK_ROW_TABLE} b
            {history}
            JOIN {SHOPS_TABLE} s ON s.id = b.shop_id
            JOIN {LINGXING_LISTING_TABLE} l
              ON l.sid = CAST(s.sid AS {sid_type}) AND l.seller_sku = b.{sku_column}
            WHERE ({where_sql})
              AND b.marketplace_id = s.marketplace_id
              AND {_exact_sql(engine, 'b.marketplace_id', 'TRIM(s.marketplace_id)')}
              AND {_exact_sql(engine, f'b.{sku_column}', 'l.seller_sku')}
              AND {submitted}
              AND {_exact_sql(engine, value('status'), "'ACCEPTED'")}
              AND {value_type('msku')} = {repr('STRING' if mysql else 'text')}
              AND {value_type('submissionId')} = {repr('STRING' if mysql else 'text')}
        """)
    query = text(" UNION ALL ".join(selects) + f" LIMIT {BULK_EVIDENCE_LIMIT + 1}")
    if expanding:
        query = query.bindparams(*(bindparam(name, expanding=True) for name in expanding))
    rows = conn.execute(query, params).mappings().all()
    if len(rows) > BULK_EVIDENCE_LIMIT:
        raise _BulkEvidenceLimit("Bulk receipt lookup exceeded its bounded result limit")
    evidence = {}
    for row in rows:
        identity = _identity(row["sid"], row["marketplace_id"], row["seller_sku"])
        if (not all(identity) or row["receipt_msku"] != identity[2]
                or not isinstance(row["submission_id"], str)
                or not row["submission_id"].strip() or row["submission_id"] == "null"):
            continue
        asin = str(row["asin"] or "").strip()
        
        if ((row["row_asin"] not in (None, "") and asin and row["row_asin"] != asin)
                or (row["receipt_asin"] not in (None, "", "null") and asin and row["receipt_asin"] != asin)):
            continue
        if identity not in evidence or row["bulk_row_id"] < evidence[identity]["bulk_row_id"]:
            evidence[identity] = dict(row)
    return evidence


def _with_bulk_evidence(item: dict, origin: dict, receipts: dict) -> dict:
    receipt = receipts.get(_identity(item.get("sid"), item.get("marketplaceId"), item.get("sellerSku")))
    if not receipt or origin["lookupStatus"] != "complete":
        return origin
    if (item.get("shopId") and str(item["shopId"]) != str(receipt["shop_id"])
            or item.get("asin") and receipt["asin"] and item["asin"] != receipt["asin"]):
        return origin
    origin["bulkSubmitted"] = True
    if origin["code"] == "erp_submit":
        return origin
    return {**origin, "code": "erp_submit", "label": SOURCE_LABELS["erp_submit"],
            "note": "匹配到本ERP批量提交且Amazon已接受的历史回执；受理不代表可售，也不能证明最初创建渠道。",
            "evidence": {"eventId": None, "operation": "SUBMIT", "recordedAt": None,
                         "submissionId": receipt["submission_id"], "acceptedCount": 1,
                         "bulkRowId": receipt["bulk_row_id"], "batchId": receipt["batch_id"],
                         "receiptTarget": receipt["receipt_target"]}}


def attach_listing_origins(engine, items: list[dict]) -> dict:
    """Bounded page history and bulk receipts retain the caller's authorized scope."""
    sids = sorted({str(item.get("sid") or "").strip() for item in items} - {""})
    marketplaces = sorted({str(item.get("marketplaceId") or "") for item in items} - {""})
    skus = sorted({str(item.get("sellerSku") or "") for item in items} - {""})
    shop_ids = sorted({item["shopId"] for item in items if item.get("shopId")})
    available, events, receipts = True, [], {}
    if sids and marketplaces and skus:
        query = text(f"""
            SELECT id, sid, shop_id, marketplace_id, sku, asin, operation,
                   status, ok, submission_id, created_at
            FROM {LISTING_SUBMISSION_EVENTS_TABLE}
            WHERE marketplace_id IN :marketplaces AND sku IN :skus
              AND (TRIM(sid) IN :sids OR (TRIM(COALESCE(sid, '')) = '' AND shop_id IN :shop_ids))
              AND operation IN ('SUBMIT', 'PATCH') AND status = 'ACCEPTED' AND ok = 1
        """).bindparams(*(bindparam(name, expanding=True) for name in ("marketplaces", "skus", "sids", "shop_ids")))
        try:
            with engine.connect() as conn:
                events = [dict(row) for row in conn.execute(query, {
                    "marketplaces": marketplaces, "skus": skus, "sids": sids, "shop_ids": shop_ids,
                }).mappings()]
                receipts = _bulk_listing_evidence(
                    engine, conn, where_sql="l.sid IN :sids AND l.seller_sku IN :skus",
                    params={"sids": sids, "skus": skus}, expanding=("sids", "skus"))
        except (SQLAlchemyError, _BulkEvidenceLimit) as exc:
            
            available = False
            logger.warning("Listing origin lookup unavailable (%s)", type(exc).__name__)
    by_sku = defaultdict(list)
    for event in events:
        by_sku[str(event.get("sku") or "")].append(event)
    for item in items:
        origin = classify_listing_origin(item, by_sku[item.get("sellerSku") or ""], available=available)
        item["creationSource"] = _with_bulk_evidence(item, origin, receipts)
    counts = Counter(item["creationSource"]["code"] for item in items)
    return {"scope": "page", "lookupStatus": "complete" if available else "unavailable",
            "counts": {code: counts[code] for code in SOURCE_LABELS}}


def empty_origin_summary() -> dict:
    activation = creation_activation()
    result = {"scope": "filtered", "lookupStatus": "complete", "dateBasis": "listing_date",
              "activation": activation, "total": 0, "counts": dict.fromkeys(SOURCE_LABELS, 0),
              "bulkSubmittedCount": 0,
              "daily": [], "monthly": _monthly_rows(activation, [], _business_today()),
              "undated": 0, "excluded": {"beforeActivation": 0, "undated": 0, "future": 0}}
    return _unavailable_summary(result) if activation["status"] == "unavailable" else result


def _unavailable_summary(result: dict) -> dict:
    return {**result, "lookupStatus": "unavailable", "total": None, "counts": None,
            "daily": None, "monthly": None, "undated": None, "excluded": None,
            "bulkSubmittedCount": None}


def fetch_origin_summary(engine, *, where_sql: str, params: dict, expand_sids: bool) -> dict:
    """Aggregate the same authorized, filtered catalog as the page, before LIMIT.

    EXISTS keeps repeated submission events from multiplying listing counts.
    The indexed equality is followed by byte equality to retain SKU case/trailing
    spaces on MySQL's otherwise case-insensitive business tables.
    """
    query = text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ l.listing_date AS listing_day,
            {_source_sql(engine)} AS source_code, COUNT(*) AS amount
        FROM {LINGXING_LISTING_TABLE} l
        LEFT JOIN {SHOPS_TABLE} s ON s.sid = l.sid
        WHERE {where_sql}
        GROUP BY l.listing_date, source_code
    """)
    if expand_sids:
        query = query.bindparams(bindparam("sids", expanding=True))
    result = empty_origin_summary()
    if result["lookupStatus"] == "unavailable":
        return result
    start = result["activation"]["startDate"]
    today = _business_today()
    days = defaultdict(Counter)
    bulk_days = Counter()
    try:
        with engine.connect() as conn:
            for row in conn.execute(query, params).mappings():
                code, amount = row["source_code"], int(row["amount"])
                try:
                    day = date.fromisoformat(str(row["listing_day"])).isoformat()
                except ValueError:
                    result["undated"] += amount
                    result["excluded"]["undated"] += amount
                    continue
                if day < start:
                    result["excluded"]["beforeActivation"] += amount
                    continue
                if day > today.isoformat():
                    result["excluded"]["future"] += amount
                    continue
                result["counts"][code] += amount
                result["total"] += amount
                days[day][code] += amount
            receipts = _bulk_listing_evidence(
                engine, conn,
                where_sql=f"({where_sql}) AND l.listing_date >= :bulk_start AND l.listing_date <= :bulk_today",
                params={**params, "bulk_start": start, "bulk_today": today.isoformat()},
                expanding=("sids",) if expand_sids else ())
            for receipt in receipts.values():
                day = str(receipt["listing_day"])
                if day not in days:
                    continue
                code = receipt["source_code"]
                if code != "erp_submit":
                    result["counts"][code] -= 1
                    result["counts"]["erp_submit"] += 1
                    days[day][code] -= 1
                    days[day]["erp_submit"] += 1
                bulk_days[day] += 1
    except (SQLAlchemyError, _BulkEvidenceLimit) as exc:
        logger.warning("Listing origin summary unavailable (%s)", type(exc).__name__)
        return _unavailable_summary(result)
    result["daily"] = [
        {"date": day, "total": sum(counts.values()),
         "bulkSubmittedCount": bulk_days[day],
         "counts": {code: counts[code] for code in SOURCE_LABELS}}
        for day, counts in sorted(days.items(), reverse=True)
    ]
    result["bulkSubmittedCount"] = sum(bulk_days.values())
    result["monthly"] = _monthly_rows(result["activation"], result["daily"], today)
    return result
