from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from listing.constants import (
    FS_DATA_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
)
from listing.db import get_db_engine
from listing.services.artwork_dashboard import IMAGE_BED_URL_REGEXP


VARIANT_SUFFIX_RE = re.compile(r"-\d+$")
DONE_STATUSES = {"done", "completed", "已完成", "已发送"}
INVALID_DESIGNERS = {"", "-", "无", "未分配", "待分配"}


@dataclass(frozen=True)
class FeishuArtworkDoneEvidence:
    sku: str
    source_sku: str
    designer: Optional[str]
    completed_at: datetime
    completed_sets: int
    inherited_from: Optional[str]
    reason: str
    raw: Dict[str, Any]


def _has_payload(value: Any) -> bool:
    text_value = str(value or "").strip()
    return text_value not in {"", "[]", "null", "NULL", "None"}


def _clean_designer(value: Any) -> Optional[str]:
    designer = str(value or "").strip()
    if designer in INVALID_DESIGNERS or len(designer) < 2 or len(designer) > 30:
        return None
    if "做一套" in designer or "尺码表" in designer:
        return None
    return designer


def _done_time(row: Dict[str, Any]) -> Optional[datetime]:
    for key in ("image_uploaded_at", "feishu_created_at", "created_at"):
        value = row.get(key)
        if isinstance(value, datetime):
            return value
        if value:
            try:
                return datetime.fromisoformat(str(value).replace("T", " ").split(".")[0])
            except ValueError:
                continue
    return None


def evidence_from_feishu_row(
    sku: str,
    row: Optional[Dict[str, Any]],
    *,
    inherited_from: Optional[str] = None,
) -> Optional[FeishuArtworkDoneEvidence]:
    if not row:
        return None

    has_content = _has_payload(row.get("content_images"))
    has_bed = _has_payload(row.get("content_images_bed"))
    status_done = str(row.get("image_status") or "").strip() in DONE_STATUSES
    uploaded_at = row.get("image_uploaded_at")
    if not (has_content or has_bed or uploaded_at or (status_done and (has_content or has_bed))):
        return None

    completed_at = _done_time(row)
    if not completed_at:
        return None

    try:
        completed_sets = int(row.get("image_completed_sets") or 1)
    except (TypeError, ValueError):
        completed_sets = 1
    completed_sets = max(1, completed_sets)

    reasons: List[str] = []
    if has_bed:
        reasons.append("content_images_bed")
    if has_content:
        reasons.append("content_images")
    if uploaded_at:
        reasons.append("image_uploaded_at")
    if status_done:
        reasons.append("image_status")

    source_sku = str(row.get("sku") or sku).strip()
    return FeishuArtworkDoneEvidence(
        sku=sku,
        source_sku=source_sku,
        designer=_clean_designer(row.get("designer")),
        completed_at=completed_at,
        completed_sets=completed_sets,
        inherited_from=inherited_from,
        reason="+".join(reasons),
        raw={
            "record_id": row.get("record_id"),
            "source_sku": source_sku,
            "designer": row.get("designer"),
            "image_status": row.get("image_status"),
            "image_uploaded_at": str(row.get("image_uploaded_at") or ""),
            "image_completed_sets": row.get("image_completed_sets"),
            "reason": "+".join(reasons),
            "inherited_from": inherited_from,
        },
    )


def _chunks(values: List[str], size: int) -> Iterable[List[str]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _load_current_unassigned(engine: Engine, sku_filter: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    image_done_expr = (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_done "
        "WHERE pi_done.sku = t.sku "
        "AND pi_done.image_type = 'artwork' "
        "AND COALESCE(pi_done.status, 'success') = 'success' "
        "AND pi_done.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_done.image_url)) > 0 "
        f"AND pi_done.image_url REGEXP '{IMAGE_BED_URL_REGEXP}' LIMIT 1) "
        "OR COALESCE(t.image_uploaded_at, m.image_uploaded_at) IS NOT NULL "
        "OR t.completed_at IS NOT NULL "
        "OR COALESCE(t.task_status, m.artwork_status) IN ('done', 'completed', '已完成', '已发送')"
        ")"
    )
    params: Dict[str, Any] = {}
    sku_sql = ""
    if sku_filter:
        sku_sql = "AND t.sku IN :sku_filter"
        params["sku_filter"] = sku_filter
    stmt = text(
        f"""
        SELECT t.sku, t.required_sets, t.completed_sets, t.designer, t.source_record_id
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE t.artwork_required = 1
          AND JSON_EXTRACT(t.source_json, '$.artwork_estimate') IS NULL
          AND (t.designer IS NULL OR CHAR_LENGTH(TRIM(t.designer)) = 0
               OR t.designer COLLATE utf8mb4_unicode_ci IN ('未分配','待分配'))
          AND NOT {image_done_expr}
          {sku_sql}
        ORDER BY t.id
        """
    )
    if sku_filter:
        stmt = stmt.bindparams(bindparam("sku_filter", expanding=True))
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(stmt, params).mappings().all()]


def _load_feishu_rows(engine: Engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    if not skus:
        return {}
    rows: Dict[str, Dict[str, Any]] = {}
    stmt = text(
        f"""
        SELECT sku, record_id, designer, image_status, image_uploaded_at, image_completed_sets,
               content_images, content_images_bed, feishu_created_at, created_at
        FROM {FS_DATA_TABLE}
        WHERE sku IN :skus
        """
    ).bindparams(bindparam("skus", expanding=True))
    with engine.connect() as conn:
        for chunk in _chunks(skus, 500):
            for row in conn.execute(stmt, {"skus": chunk}).mappings().all():
                rows[str(row.get("sku") or "").strip()] = dict(row)
    return rows


def find_done_evidence_for_unassigned(
    engine: Engine,
    *,
    sku_filter: Optional[List[str]] = None,
) -> List[FeishuArtworkDoneEvidence]:
    unassigned = _load_current_unassigned(engine, sku_filter)
    skus = [str(row.get("sku") or "").strip() for row in unassigned if row.get("sku")]
    roots = {sku: VARIANT_SUFFIX_RE.sub("", sku) for sku in skus}
    feishu_rows = _load_feishu_rows(engine, sorted(set(skus + list(roots.values()))))

    evidences: List[FeishuArtworkDoneEvidence] = []
    for sku in skus:
        exact = evidence_from_feishu_row(sku, feishu_rows.get(sku))
        if exact:
            evidences.append(exact)
            continue

        root = roots.get(sku)
        if root and root != sku:
            inherited = evidence_from_feishu_row(sku, feishu_rows.get(root), inherited_from=root)
            if inherited:
                evidences.append(inherited)
    return evidences


def _payload(evidence: FeishuArtworkDoneEvidence) -> Dict[str, Any]:
    detail = {
        "source": "fs_data_done_evidence",
        "sourceSku": evidence.source_sku,
        "inheritedFrom": evidence.inherited_from,
        "reason": evidence.reason,
        "raw": evidence.raw,
    }
    return {
        "sku": evidence.sku,
        "designer": evidence.designer,
        "completed_at": evidence.completed_at,
        "completed_sets": evidence.completed_sets,
        "note": (
            f"旧飞书完成图证据回填; 继承父SKU {evidence.inherited_from}"
            if evidence.inherited_from
            else "旧飞书完成图证据回填"
        ),
        "source_json": json.dumps(detail, ensure_ascii=False),
        "source_key": f"feishu_artwork_done_sync:{evidence.sku}",
        "event_detail": json.dumps(detail, ensure_ascii=False),
    }


TASK_UPDATE_SQL = text(
    f"""
    UPDATE {LISTING_ARTWORK_TASKS_TABLE}
    SET task_status = 'done',
        designer = COALESCE(:designer, designer),
        completed_sets = GREATEST(COALESCE(completed_sets, 0), :completed_sets),
        image_uploaded_at = COALESCE(image_uploaded_at, :completed_at),
        completed_at = COALESCE(completed_at, :completed_at),
        confirmed_at = COALESCE(confirmed_at, :completed_at),
        note = :note,
        source_json = JSON_SET(
            COALESCE(source_json, JSON_OBJECT()),
            '$.feishu_artwork_done_sync',
            JSON_EXTRACT(:source_json, '$')
        ),
        updated_at = NOW()
    WHERE sku = :sku
    """
)

MASTER_UPDATE_SQL = text(
    f"""
    UPDATE {LISTING_PRODUCT_MASTER_TABLE}
    SET artwork_status = 'done',
        designer = COALESCE(:designer, designer),
        image_completed_sets = GREATEST(COALESCE(image_completed_sets, 0), :completed_sets),
        image_uploaded_at = COALESCE(image_uploaded_at, :completed_at),
        source_json = JSON_SET(
            COALESCE(source_json, JSON_OBJECT()),
            '$.feishu_artwork_done_sync',
            JSON_EXTRACT(:source_json, '$')
        ),
        updated_at = NOW()
    WHERE sku = :sku
    """
)

EVENT_UPSERT_SQL = text(
    f"""
    INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
        sku, event_type, source_key, actor, event_title, event_detail, occurred_at
    ) VALUES (
        :sku, 'ARTWORK_STATUS_IMPORT', :source_key, 'system',
        '旧飞书完成图证据回填', JSON_EXTRACT(:event_detail, '$'), :completed_at
    )
    ON DUPLICATE KEY UPDATE
        event_detail = VALUES(event_detail),
        occurred_at = VALUES(occurred_at)
    """
)


def apply_evidences(
    engine: Engine,
    evidences: List[FeishuArtworkDoneEvidence],
    *,
    dry_run: bool = True,
) -> Dict[str, Any]:
    payloads = [_payload(e) for e in evidences]
    if dry_run or not payloads:
        return {
            "dry_run": dry_run,
            "candidates": len(payloads),
            "updated_tasks": 0,
            "updated_master": 0,
            "events": 0,
            "skus": [p["sku"] for p in payloads],
        }

    with engine.begin() as conn:
        from listing.services.artwork_legacy_guard import unmanaged_rows
        payloads, protected = unmanaged_rows(conn, payloads)
        task_count = sum(int(conn.execute(TASK_UPDATE_SQL, p).rowcount or 0) for p in payloads)
        master_count = sum(int(conn.execute(MASTER_UPDATE_SQL, p).rowcount or 0) for p in payloads)
        event_count = sum(int(conn.execute(EVENT_UPSERT_SQL, p).rowcount or 0) for p in payloads)

    return {
        "dry_run": dry_run,
        "candidates": len(payloads),
        "updated_tasks": task_count,
        "updated_master": master_count,
        "events": event_count,
        "skus": [p["sku"] for p in payloads],
        "protected_skus": protected,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="从旧 fs_data 完成图证据回填统一作图完成状态")
    parser.add_argument("--execute", action="store_true", help="真正写入数据库; 默认只 dry-run")
    parser.add_argument("--sku", action="append", default=None, help="只处理指定 SKU; 可重复传")
    args = parser.parse_args()

    engine = get_db_engine()
    sku_filter = [str(s).strip().upper() for s in args.sku or [] if str(s).strip()]
    evidences = find_done_evidence_for_unassigned(engine, sku_filter=sku_filter or None)
    result = apply_evidences(engine, evidences, dry_run=not args.execute)
    result["details"] = [e.raw | {"sku": e.sku, "completed_at": str(e.completed_at)} for e in evidences]
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
