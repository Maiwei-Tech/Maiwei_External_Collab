"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import hashlib
import re
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.constants import (
    LISTING_RECORDS_TABLE,
    LISTING_SUBMISSION_EVENTS_TABLE,
)


_LIFECYCLE_LABELS = {
    "failure": "处理失败", "retry": "人工重试", "submitting": "开始提交",
    "accepted": "Amazon 已受理，等待确认", "confirmed": "目录已确认",
    "buyable": "已观察到可售", "unknown": "结果待确认",
    "validation": "校验", "fix": "已应用修改",
}


def _safe_timeline_text(value: Any, limit: int = 500) -> str:
    """Only short diagnostic text; never return response bodies or credentials."""
    value = str(value or "")
    value = re.sub(r"https?://\S+", "[链接已隐藏]", value)
    value = re.sub(r"(?i)(?:bearer\s+|(?:refresh_token|access_token|client_secret|authorization|password)[\"']?\s*[=:]\s*[\"']?(?:bearer\s+)?)[^\s,;\"']+", "[凭证已隐藏]", value)
    return value[:limit]


def _timeline_issues(issues: Any) -> list[dict]:
    if not isinstance(issues, list):
        return []
    return [{"code": _safe_timeline_text(i.get("code"), 80),
             "message": _safe_timeline_text(i.get("message"))}
            for i in issues[:50] if isinstance(i, dict)]


def _exact_identity_sql(engine: Engine, *, prefix: str = "") -> str:
    binary = "BINARY" if engine.dialect.name == "mysql" else "BLOB"
    return " AND ".join(
        f"{prefix}{key} = :{key} AND CAST({prefix}{key} AS {binary}) = CAST(:{key} AS {binary})"
        for key in ("seller_id", "marketplace_id", "sku")
    )


def append_listing_lifecycle_event(
    engine: Engine, *, shop: Optional[dict], auth: dict, sku: str,
    marketplace_id: str, operation: str, status: str, stage: str,
    product_type: Optional[str] = None, issues: Optional[list] = None,
    submission_id: Optional[str] = None, asin: Optional[str] = None,
    actor_name: Optional[str] = None, label: Optional[str] = None,
    connection=None, deduplicate: bool = False, snapshot: Optional[dict] = None,
) -> Optional[int]:
    """Append a process node without replacing the latest business result.

    ``connection`` joins a caller's transaction (notably manual bulk retry).
    Query observations are serialized on the identity record and deduplicated.
    No credentials, request payload or raw response is persisted by this helper.
    """
    seller_id = (auth or {}).get("seller_id") or (auth or {}).get("sellerId")
    if not seller_id or not marketplace_id or not sku:
        return None
    if stage not in _LIFECYCLE_LABELS:
        raise ValueError("Unsupported Listing lifecycle stage")
    if operation not in {"SUBMIT", "PATCH", "QUERY", "VALIDATION_PREVIEW", "LOCAL_VALIDATION"}:
        raise ValueError("Unsupported Listing lifecycle operation")
    identity = {"seller_id": seller_id, "marketplace_id": marketplace_id, "sku": sku}
    params = {**identity, "shop_id": (shop or {}).get("id"), "sid": (shop or {}).get("sid"),
              "shop_name": (shop or {}).get("shopName") or (shop or {}).get("name"),
              "product_type": product_type, "asin": asin, "status": status,
              "submission_id": submission_id, "operation": operation,
              "ok": int(stage in {"accepted", "confirmed", "buyable", "fix", "retry"}),
              "issues_json": _json_text(issues or [])}
    meta = {"stage": stage, "label": _safe_timeline_text(label or _LIFECYCLE_LABELS[stage]),
            "actorName": _safe_timeline_text(actor_name, 120) or None}
    if deduplicate:
        meta["observationFingerprint"] = hashlib.sha256(
            json.dumps(snapshot or {"stage": stage, "status": status, "asin": asin,
                                    "issues": _timeline_issues(issues)},
                       sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
    params["response_json"] = _json_text({"_lifecycle": meta})
    with (nullcontext(connection) if connection is not None else engine.begin()) as conn:
        suffix = ("ON DUPLICATE KEY UPDATE id=id" if engine.dialect.name == "mysql"
                  else "ON CONFLICT(seller_id,marketplace_id,sku) DO NOTHING")
        conn.execute(text(f"""INSERT INTO {LISTING_RECORDS_TABLE}
            (seller_id,marketplace_id,sku,shop_id,sid,shop_name)
            VALUES (:seller_id,:marketplace_id,:sku,:shop_id,:sid,:shop_name) {suffix}"""), params)
        lock = " FOR UPDATE" if engine.dialect.name == "mysql" else ""
        record_id = conn.execute(text(f"SELECT id FROM {LISTING_RECORDS_TABLE} WHERE "
            + _exact_identity_sql(engine) + " LIMIT 1" + lock), identity).scalar()
        if not record_id:
            
            return None
        params["record_id"] = record_id
        if deduplicate:
            previous = conn.execute(text(f"SELECT response_json FROM {LISTING_SUBMISSION_EVENTS_TABLE} "
                "WHERE record_id=:record_id ORDER BY created_at DESC,id DESC LIMIT 1"),
                params).scalar()
            previous_response = _parse_json_text(previous, {})
            previous_meta = previous_response.get("_lifecycle") if isinstance(previous_response, dict) else None
            previous_meta = previous_meta if isinstance(previous_meta, dict) else {}
            if previous_meta.get("observationFingerprint") == meta["observationFingerprint"]:
                return None
        result = conn.execute(text(f"""INSERT INTO {LISTING_SUBMISSION_EVENTS_TABLE}
            (record_id,shop_id,sid,shop_name,marketplace_id,seller_id,sku,product_type,
             asin,status,submission_id,operation,ok,issues_json,response_json)
            VALUES (:record_id,:shop_id,:sid,:shop_name,:marketplace_id,:seller_id,:sku,:product_type,
                    :asin,:status,:submission_id,:operation,:ok,:issues_json,:response_json)"""), params)
        return result.lastrowid


def record_listing_observation(
    engine: Engine, *, shop: Optional[dict], auth: dict, sku: str, marketplace_id: str,
    amazon_result: dict, product_type: Optional[str] = None,
    actor_name: Optional[str] = None, connection=None,
) -> Optional[int]:
    """Record only observed state changes; acceptance alone is never confirmation."""
    summaries = (amazon_result or {}).get("summaries") or []
    summary = next((s for s in summaries if isinstance(s, dict)
                    and (not s.get("marketplaceId") or s["marketplaceId"] == marketplace_id)), {})
    asin = str(summary.get("asin") or "").strip() or None
    statuses = summary.get("status") or []
    if not isinstance(statuses, list):
        statuses = [statuses]
    statuses = sorted(str(s) for s in statuses)
    issues = amazon_result.get("issues")
    issues = issues if isinstance(issues, list) else None
    errors = [i for i in issues or [] if isinstance(i, dict) and str(i.get("severity") or "").upper() == "ERROR"]
    stage = ("failure" if errors else "buyable" if asin and "BUYABLE" in statuses and isinstance(issues, list)
             else "confirmed" if asin and isinstance(issues, list) else "unknown")
    attrs = amazon_result.get("attributes") or {}
    attrs = attrs if isinstance(attrs, dict) else {}
    snapshot = {"asin": asin, "statuses": statuses, "stage": stage,
                "issues": sorted(_timeline_issues(issues), key=lambda i: (i["code"], i["message"])),
                "issuesObserved": isinstance(issues, list),
                "relationship": {k: attrs[k] for k in ("parentage_level", "child_parent_sku_relationship") if k in attrs}}
    return append_listing_lifecycle_event(
        engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplace_id,
        operation="QUERY", status=",".join(statuses) or "PENDING", stage=stage,
        product_type=product_type or summary.get("productType"), issues=issues,
        asin=asin, actor_name=actor_name, connection=connection, deduplicate=True, snapshot=snapshot,
        label="目录存在，仍有问题" if asin and errors else None)


def record_listing_input_changes(engine: Engine, *, shop: Optional[dict], auth: dict,
                                 sku: str, marketplace_id: str, payload: dict,
                                 actor_name: Optional[str] = None) -> Optional[int]:
    """Compare actual resubmitted attributes; never claim a browser draft was saved."""
    seller = (auth or {}).get("seller_id") or (auth or {}).get("sellerId")
    attributes = (payload or {}).get("attributes")
    if not seller or not marketplace_id or not sku or not isinstance(attributes, dict):
        return None
    with engine.connect() as conn:
        previous = conn.execute(text(f"SELECT payload_json FROM {LISTING_SUBMISSION_EVENTS_TABLE} WHERE "
            + _exact_identity_sql(engine)
            + " AND operation='SUBMIT' AND payload_json IS NOT NULL ORDER BY created_at DESC,id DESC LIMIT 1"),
            {"seller_id": seller, "marketplace_id": marketplace_id, "sku": sku}).scalar()
    previous = _parse_json_text(previous, None)
    old_attributes = previous.get("attributes") if isinstance(previous, dict) else None
    if not isinstance(old_attributes, dict):
        return None
    changed = sorted(key for key in set(old_attributes) | set(attributes)
                     if (key not in old_attributes or key not in attributes
                         or old_attributes[key] != attributes[key]))
    if not changed:
        return None
    fields = "、".join(changed[:20])
    if len(changed) > 20:
        fields += f"等 {len(changed)} 项"
    return append_listing_lifecycle_event(engine, shop=shop, auth=auth, sku=sku,
        marketplace_id=marketplace_id, product_type=payload.get("productType"),
        operation="LOCAL_VALIDATION", status="CHANGED", stage="fix", actor_name=actor_name,
        label=f"重新提交的资料已修改：{fields}（尚非 Amazon 保存确认）")


def _timeline_stage(row: dict, meta: dict) -> str:
    if meta.get("stage") in _LIFECYCLE_LABELS:
        return meta["stage"]
    operation, status = row.get("operation"), str(row.get("status") or "").upper()
    issues = _parse_json_text(row.get("issues_json"), [])
    issues = issues if isinstance(issues, list) else []
    errors = any(isinstance(i, dict) and str(i.get("severity") or "").upper() == "ERROR" for i in issues)
    if status in {"INVALID", "REJECTED", "LOCAL_INVALID", "PATCH_FAILED"} or errors:
        return "failure"
    if operation in {"SUBMIT", "PATCH"} and status == "ACCEPTED" and row.get("ok") in (1, "1", True):
        return "accepted"
    if operation in {"VALIDATE", "VALIDATION_PREVIEW", "LOCAL_VALIDATION"}:
        return "validation"
    return "unknown"


def build_listing_timeline(rows: list[dict], *, sku: str, shop_id: int,
                           truncated: bool = False, limit: int = 500) -> dict:
    events = []
    previous = None
    first_failure = confirmed_after_failure = None
    summary = {"firstAttemptAt": None, "firstFailureAt": None, "acceptedAt": None,
               "confirmedAt": None, "buyableAt": None, "recoverySeconds": None,
               "recoveryTarget": None, "attemptCount": 0}
    awaiting_receipts = 0
    for row in rows:
        response = _parse_json_text(row.get("response_json"), {})
        meta = response.get("_lifecycle") if isinstance(response, dict) else None
        meta = meta if isinstance(meta, dict) else {}
        stage = _timeline_stage(row, meta)
        when = _to_iso(row.get("created_at"))
        try:
            when_dt = datetime.fromisoformat(when) if when else None
        except ValueError:
            when_dt = None
        if when_dt:
            local_zone = timezone(timedelta(hours=8))
            when_dt = when_dt.replace(tzinfo=local_zone) if when_dt.tzinfo is None else when_dt.astimezone(local_zone)
            when = when_dt.isoformat(timespec="seconds")
        elapsed = max(0, int((when_dt - previous).total_seconds())) if when_dt and previous else None
        events.append({"id": row.get("id"), "occurredAt": when,
                       "operation": row.get("operation"), "stage": stage,
                       "label": _safe_timeline_text(meta.get("label") or _LIFECYCLE_LABELS[stage]),
                       "status": _safe_timeline_text(row.get("status"), 100),
                       "issues": _timeline_issues(_parse_json_text(row.get("issues_json"), [])),
                       "submissionId": row.get("submission_id"),
                       "actorName": _safe_timeline_text(meta.get("actorName"), 120) or None,
                       "durationSincePreviousSeconds": elapsed})
        previous = when_dt
        if row.get("operation") == "SUBMIT":
            summary["firstAttemptAt"] = summary["firstAttemptAt"] or when
            if stage == "submitting":
                summary["attemptCount"] += 1
                awaiting_receipts += 1
            elif stage in {"accepted", "failure", "unknown"}:
                if not awaiting_receipts:
                    summary["attemptCount"] += 1
                else:
                    awaiting_receipts -= 1
        for target, stages in (("firstFailureAt", {"failure"}), ("acceptedAt", {"accepted"}),
                               ("confirmedAt", {"confirmed", "buyable"}), ("buyableAt", {"buyable"})):
            if stage in stages:
                summary[target] = summary[target] or when
        if stage == "failure" and first_failure is None:
            first_failure = when_dt
        if stage in {"confirmed", "buyable"} and first_failure and confirmed_after_failure is None and when_dt:
            confirmed_after_failure = when_dt
            summary["recoveryTarget"] = stage
    if first_failure and confirmed_after_failure:
        summary["recoverySeconds"] = max(0, int((confirmed_after_failure - first_failure).total_seconds()))
    if truncated:
        
        summary = dict.fromkeys(summary)
    return {"sku": sku, "shopId": shop_id, "historyComplete": False,
            "historyNote": ("历史过程可能未完整留存；提交次数只统计已留存节点，可能低于实际次数。"
                            "确认/可售时间为首次回查观察时间，非 Amazon 实际完成时间。"
                            + ("记录超过上限，仅展示最早节点，不计算完整耗时。" if truncated else "")),
            "truncated": truncated, "limit": limit, "timezone": "Asia/Shanghai",
            "summary": summary, "events": events}


def get_listing_timeline(engine: Engine, *, shop: dict, sku: str, limit: int = 500) -> dict:
    """Read-only, explicitly authorized shop; no Amazon access or payload exposure."""
    seller = shop.get("sp_seller_id") or shop.get("seller_id") or shop.get("sellerId")
    marketplace = shop.get("marketplace_id") or shop.get("marketplaceId")
    if not seller or not marketplace:
        raise ValueError("店铺卖家或站点资料不完整，无法核对历史")
    limit = max(1, min(int(limit), 1000))
    params = {"seller_id": seller, "marketplace_id": marketplace, "sku": sku,
              "shop_id": shop["id"], "limit": limit + 1}
    with engine.connect() as conn:
        rows = conn.execute(text(f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,operation,status,ok,issues_json,response_json,
                       submission_id,created_at FROM {LISTING_SUBMISSION_EVENTS_TABLE}
            WHERE {_exact_identity_sql(engine)} AND (shop_id IS NULL OR shop_id=0 OR shop_id=:shop_id)
            ORDER BY created_at,id LIMIT :limit"""), params).mappings().all()
    return build_listing_timeline([dict(r) for r in rows[:limit]], sku=sku, shop_id=shop["id"],
                                  truncated=len(rows) > limit, limit=limit)





def _parse_json_text(value: Any, fallback: Any) -> Any:
    """LONGTEXT 列里可能存 JSON 字符串/已是 dict/list/None。

    跟 server.js parseJsonText 行为对齐:None / 非字符串原样返;
    字符串 JSON.parse 失败 → 返 fallback。
    """
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str):
        return fallback
    s = value.strip()
    if not s:
        return fallback
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        return fallback


def _json_text(value: Any) -> Optional[str]:
    """与 server.js jsonText 对齐:None → None,其余 JSON.stringify。"""
    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None


def _to_iso(dt: Any) -> Optional[str]:
    """datetime → ISO 字符串(返给前端用),字符串原样返,其余 None。"""
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.isoformat(sep=" ", timespec="seconds")
    if isinstance(dt, str):
        return dt
    return None





def _first_summary(listing: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """SP-API getListingsItem 返回里 summaries[0]。"""
    if not listing:
        return None
    summaries = listing.get("summaries") or (listing.get("data") or {}).get("summaries") or []
    if isinstance(summaries, list) and summaries:
        return summaries[0]
    return None


def _extract_asin_from_amazon_result(result: Optional[Dict[str, Any]]) -> Optional[str]:
    if not result:
        return None
    summary = _first_summary(result)
    if summary and summary.get("asin"):
        return summary["asin"]
    identifiers = result.get("identifiers") or (result.get("raw") or {}).get("identifiers") or []
    if isinstance(identifiers, list) and identifiers:
        first = identifiers[0]
        if isinstance(first, dict) and first.get("asin"):
            return first["asin"]
    return result.get("asin")


def _extract_status_from_amazon_result(result: Optional[Dict[str, Any]]) -> Optional[str]:
    if not result:
        return None
    summary = _first_summary(result)
    if summary:
        statuses = summary.get("status")
        if isinstance(statuses, list) and statuses:
            return ",".join(str(s) for s in statuses)
    return result.get("status") or (result.get("raw") or {}).get("status")





def public_listing_record(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """`amazon_listing_records` 行 → 前端 ListingRecordOut 形状。"""
    if not row:
        return None
    return {
        "id": row.get("id"),
        "shopId": row.get("shop_id"),
        "sid": row.get("sid"),
        "shopName": row.get("shop_name"),
        "marketplaceId": row.get("marketplace_id"),
        "sellerId": row.get("seller_id"),
        "sku": row.get("sku"),
        "productType": row.get("product_type"),
        "asin": row.get("asin"),
        "latestStatus": row.get("latest_status"),
        "submissionId": row.get("submission_id"),
        "ok": int(row.get("ok") or 0) == 1,
        "issues": _parse_json_text(row.get("issues_json"), []),
        "attributes": _parse_json_text(row.get("attributes_json"), {}),
        "payload": _parse_json_text(row.get("payload_json"), None),
        "response": _parse_json_text(row.get("response_json"), None),
        "productDetail": _parse_json_text(row.get("product_detail_json"), None),
        "lastOperation": row.get("last_operation"),
        "submittedAt": _to_iso(row.get("submitted_at")),
        "lastCheckedAt": _to_iso(row.get("last_checked_at")),
        "createdAt": _to_iso(row.get("created_at")),
        "updatedAt": _to_iso(row.get("updated_at")),
    }


def public_listing_event(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """`amazon_listing_submission_events` 行 → 前端形状。"""
    if not row:
        return None
    return {
        "id": row.get("id"),
        "recordId": row.get("record_id"),
        "shopId": row.get("shop_id"),
        "sid": row.get("sid"),
        "shopName": row.get("shop_name"),
        "marketplaceId": row.get("marketplace_id"),
        "sellerId": row.get("seller_id"),
        "sku": row.get("sku"),
        "productType": row.get("product_type"),
        "asin": row.get("asin"),
        "status": row.get("status"),
        "submissionId": row.get("submission_id"),
        "operation": row.get("operation"),
        "ok": int(row.get("ok") or 0) == 1,
        "issues": _parse_json_text(row.get("issues_json"), []),
        "payload": _parse_json_text(row.get("payload_json"), None),
        "response": _parse_json_text(row.get("response_json"), None),
        "createdAt": _to_iso(row.get("created_at")),
    }





def upsert_listing_record(
    engine: Engine,
    *,
    shop: Optional[Dict[str, Any]],
    auth: Dict[str, Any],
    sku: str,
    marketplace_id: str,
    product_type: Optional[str],
    payload: Optional[Dict[str, Any]],
    amazon_result: Optional[Dict[str, Any]],
    operation: str = "SUBMIT",
    checked: bool = False,
) -> Optional[Dict[str, Any]]:
    """主接口:每次 submit/validate/query 都调一次。

    源 Node:server.js L405-508
    - 主键:(seller_id, marketplace_id, sku),冲突走 ON DUPLICATE KEY UPDATE
    - submitted_at:operation != QUERY 时刷新
    - last_checked_at:checked == True 时刷新
    - product_detail_json:checked == True 时才写(避免 SUBMIT 覆盖最新查询)
    - 普通操作追加事件；QUERY 仅在回查摘要变化时追加观察节点

    返:UPSERT 后的最新 record(public_listing_record 形状)
    """
    seller_id = (auth or {}).get("seller_id") or (auth or {}).get("sellerId") \
        or (amazon_result or {}).get("sellerId") or ""
    if not seller_id or not marketplace_id or not sku:
        return None

    asin = _extract_asin_from_amazon_result(amazon_result)
    status = _extract_status_from_amazon_result(amazon_result)
    issues = (amazon_result or {}).get("issues") or []
    attributes = (amazon_result or {}).get("attributes") \
        or (payload or {}).get("attributes")
    
    if amazon_result is not None and "ok" in amazon_result:
        ok_flag = bool(amazon_result["ok"])
    else:
        ok_flag = status != "INVALID"
    submission_id = (amazon_result or {}).get("submissionId") \
        or ((amazon_result or {}).get("raw") or {}).get("submissionId")

    shop_id = (shop or {}).get("id")
    sid = (shop or {}).get("sid")
    shop_name = (shop or {}).get("shopName") or (shop or {}).get("name") \
        or (shop or {}).get("Shop_Name")
    product_type_final = product_type or (_first_summary(amazon_result) or {}).get("productType")

    upsert_sql = text(f"""
        INSERT INTO {LISTING_RECORDS_TABLE}
          (shop_id, sid, shop_name, marketplace_id, seller_id, sku, product_type, asin,
           latest_status, submission_id, ok, issues_json, attributes_json, payload_json,
           response_json, product_detail_json, last_operation,
           submitted_at, last_checked_at)
        VALUES
          (:shop_id, :sid, :shop_name, :marketplace_id, :seller_id, :sku, :product_type, :asin,
           :status, :submission_id, :ok, :issues_json, :attributes_json, :payload_json,
           :response_json, :product_detail_json, :operation,
           {'NULL' if operation == 'QUERY' else 'NOW()'},
           {'NOW()' if checked else 'NULL'})
        ON DUPLICATE KEY UPDATE
          shop_id      = COALESCE(VALUES(shop_id), shop_id),
          sid          = COALESCE(VALUES(sid), sid),
          shop_name    = COALESCE(VALUES(shop_name), shop_name),
          product_type = COALESCE(VALUES(product_type), product_type),
          asin         = COALESCE(VALUES(asin), asin),
          latest_status= COALESCE(VALUES(latest_status), latest_status),
          submission_id= COALESCE(VALUES(submission_id), submission_id),
          ok           = VALUES(ok),
          issues_json  = VALUES(issues_json),
          attributes_json = COALESCE(VALUES(attributes_json), attributes_json),
          payload_json    = COALESCE(VALUES(payload_json), payload_json),
          response_json   = VALUES(response_json),
          product_detail_json = CASE WHEN :checked_flag = 1
                                     THEN VALUES(product_detail_json)
                                     ELSE product_detail_json END,
          last_operation = VALUES(last_operation),
          submitted_at   = CASE WHEN :op_for_submitted = 'QUERY'
                                THEN submitted_at ELSE NOW() END,
          last_checked_at= CASE WHEN :checked_flag2 = 1
                                THEN NOW() ELSE last_checked_at END,
          updated_at = NOW()
    """)

    params = {
        "shop_id": shop_id,
        "sid": sid,
        "shop_name": shop_name,
        "marketplace_id": marketplace_id,
        "seller_id": seller_id,
        "sku": sku,
        "product_type": product_type_final,
        "asin": asin,
        "status": status,
        "submission_id": submission_id,
        "ok": 1 if ok_flag else 0,
        "issues_json": _json_text(issues),
        "attributes_json": _json_text(attributes),
        "payload_json": _json_text(payload),
        "response_json": _json_text(amazon_result),
        "product_detail_json": _json_text(amazon_result) if checked else None,
        "operation": operation,
        "checked_flag": 1 if checked else 0,
        "op_for_submitted": operation,
        "checked_flag2": 1 if checked else 0,
    }

    with engine.begin() as conn:
        conn.execute(upsert_sql, params)
        
        row = conn.execute(
            text(f"""
                SELECT * FROM {LISTING_RECORDS_TABLE}
                WHERE seller_id = :seller_id
                  AND marketplace_id = :marketplace_id
                  AND sku = :sku
                LIMIT 1
            """),
            {"seller_id": seller_id, "marketplace_id": marketplace_id, "sku": sku},
        ).mappings().first()

        record_dict = dict(row) if row else None
        record_id = record_dict.get("id") if record_dict else None

        
        if operation != "QUERY" and record_id:
            conn.execute(
                text(f"""
                    INSERT INTO {LISTING_SUBMISSION_EVENTS_TABLE}
                      (record_id, shop_id, sid, shop_name, marketplace_id, seller_id, sku,
                       product_type, asin, status, submission_id, operation, ok,
                       issues_json, payload_json, response_json)
                    VALUES
                      (:record_id, :shop_id, :sid, :shop_name, :marketplace_id, :seller_id, :sku,
                       :product_type, :asin, :status, :submission_id, :operation, :ok,
                       :issues_json, :payload_json, :response_json)
                """),
                {
                    "record_id": record_id,
                    "shop_id": shop_id,
                    "sid": sid,
                    "shop_name": shop_name,
                    "marketplace_id": marketplace_id,
                    "seller_id": seller_id,
                    "sku": sku,
                    "product_type": product_type_final,
                    "asin": asin,
                    "status": status,
                    "submission_id": submission_id,
                    "operation": operation,
                    "ok": 1 if ok_flag else 0,
                    "issues_json": _json_text(issues),
                    "payload_json": _json_text(payload),
                    "response_json": _json_text(amazon_result),
                },
            )

    if operation == "QUERY" and checked and amazon_result:
        record_listing_observation(
            engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplace_id,
            product_type=product_type_final, amazon_result=amazon_result,
            actor_name=(amazon_result.get("_lifecycle") or {}).get("actorName"))

    
    
    if operation != "QUERY" and status == "ACCEPTED" and product_type_final:
        try:
            from listing.services import accepted_patterns as _ap
            _ap.on_accepted_submission(engine, marketplace_id=marketplace_id,
                                       product_type=product_type_final)
        except Exception as _exc:  
            print(f"[accepted-patterns] hook skipped: {_exc}")

    return public_listing_record(record_dict)





def get_listing_record_history(
    engine: Engine,
    *,
    record_id: Optional[int] = None,
    seller_id: Optional[str] = None,
    marketplace_id: Optional[str] = None,
    sku: Optional[str] = None,
    limit: int = 20,
) -> List[Dict[str, Any]]:
    """submission_events 历史 — 按 record_id 或 (seller_id, marketplace_id, sku) 查。

    源 Node:server.js L510-528
    """
    safe_limit = max(1, min(int(limit or 20), 100))

    if record_id:
        sql = text(f"""
            SELECT * FROM {LISTING_SUBMISSION_EVENTS_TABLE}
            WHERE record_id = :record_id
            ORDER BY created_at DESC
            LIMIT :limit
        """)
        params = {"record_id": record_id, "limit": safe_limit}
    elif seller_id and marketplace_id and sku:
        sql = text(f"""
            SELECT * FROM {LISTING_SUBMISSION_EVENTS_TABLE}
            WHERE seller_id = :seller_id
              AND marketplace_id = :marketplace_id
              AND sku = :sku
            ORDER BY created_at DESC
            LIMIT :limit
        """)
        params = {
            "seller_id": seller_id,
            "marketplace_id": marketplace_id,
            "sku": sku,
            "limit": safe_limit,
        }
    else:
        return []

    with engine.connect() as conn:
        rows = conn.execute(sql, params).mappings().all()
    return [evt for evt in (public_listing_event(dict(r)) for r in rows) if evt]





def get_listing_records(
    engine: Engine,
    *,
    shop_id: Optional[int] = None,
    marketplace_id: Optional[str] = None,
    sku: Optional[str] = None,
    store_names: Optional[List[str]] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """listing_records 主表查询 — 支持 (shop_id, marketplace_id, sku) 任意组合过滤。

    源 Node:server.js L530-545
    返按 updated_at DESC 排序。

    store_names:非 None 时按 shop_name 白名单过滤(普通员工 SKU-only 查询时用来限定
    只看自己可见店铺的记录);空列表 → 直接返空(无可见店铺)。admin 传 None 不限。
    """
    clauses: List[str] = []
    params: Dict[str, Any] = {}

    if shop_id is not None:
        try:
            sid_int = int(shop_id)
            if sid_int > 0:
                clauses.append("shop_id = :shop_id")
                params["shop_id"] = sid_int
        except (TypeError, ValueError):
            pass
    if marketplace_id:
        clauses.append("marketplace_id = :marketplace_id")
        params["marketplace_id"] = marketplace_id
    if sku:
        clauses.append("sku = :sku")
        params["sku"] = sku
    if store_names is not None:
        if not store_names:
            return []  
        name_ph = []
        for i, nm in enumerate(store_names):
            key = f"store_name_{i}"
            name_ph.append(f":{key}")
            params[key] = nm
        clauses.append(f"shop_name IN ({', '.join(name_ph)})")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit or 50), 200))
    params["limit"] = safe_limit

    sql = text(f"""
        SELECT * FROM {LISTING_RECORDS_TABLE}
        {where}
        ORDER BY updated_at DESC
        LIMIT :limit
    """)

    with engine.connect() as conn:
        rows = conn.execute(sql, params).mappings().all()
    return [rec for rec in (public_listing_record(dict(r)) for r in rows) if rec]





def find_shop_for_listing_record(
    engine: Engine,
    *,
    shop_id: Optional[int] = None,
    marketplace_id: Optional[str] = None,
    seller_id: Optional[str] = None,
    store_names: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """找 shop —— 优先按 shop_id,否则按 (marketplace_id, seller_id) 组合。

    源 Node:server.js L391-403 findShopForListingRecord

    scope:store_names 跟 queries.py 一致,None=admin / [] 无可见 / list 过滤。
    """
    
    from listing.queries import fetch_shop_by_id, fetch_shops

    if shop_id is not None:
        try:
            sid_int = int(shop_id)
            if sid_int > 0:
                found = fetch_shop_by_id(engine, sid_int, store_names)
                if found:
                    return found
        except (TypeError, ValueError):
            pass

    if not marketplace_id and not seller_id:
        return None

    
    shops = fetch_shops(engine, store_names)
    for s in shops:
        if marketplace_id and s.get("marketplace_id") != marketplace_id:
            continue
        if seller_id and s.get("sp_seller_id") != seller_id:
            continue
        return s
    return None
