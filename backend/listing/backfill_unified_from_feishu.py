"""Incrementally backfill unified listing tables from legacy Feishu cache.

This script is intentionally safe to re-run. It reads `fs_data` and
`fs_image_uploads`, then fills/updates only the new `listing_*` tables.
It does not change the legacy Feishu tables.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text

from listing.create_unified_tables import (
    IMAGE_INSERT,
    _hash_url,
    _iter_urls,
    _provider,
    ensure_schema_columns,
)
from listing.db import get_db_engine, get_listing_db_config


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return str(value)


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ")
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _row_json(row: dict[str, Any]) -> str:
    return json.dumps(row, ensure_ascii=False, default=_json_default)


def _has_value(value: Any) -> bool:
    text_value = _clean(value)
    return text_value not in (None, "[]", "null", "NULL")


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return int(value)
    match = re.search(r"-?\d+", str(value))
    if not match:
        return None
    return int(match.group(0))


def _to_decimal(value: Any) -> Decimal | None:
    text_value = _clean(value)
    if text_value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text_value)
    if not match:
        return None
    try:
        return Decimal(match.group(0))
    except InvalidOperation:
        return None


def _source_time(row: dict[str, Any]) -> Any:
    for key in ("updated_at", "synced_at", "image_uploaded_at", "feishu_created_at", "created_at"):
        if row.get(key) is not None:
            return row.get(key)
    return None


def _first_url(row: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        for url in _iter_urls(row.get(key)):
            return url
    return None


def _parse_raw_fields(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    text_value = _clean(value)
    if not text_value:
        return {}
    try:
        parsed = json.loads(text_value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _field_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, Decimal)):
        return str(value).strip()
    if isinstance(value, list):
        return "\n".join(part for part in (_field_text(item) for item in value) if part).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            text_value = _field_text(value.get(key))
            if text_value:
                return text_value
        return "\n".join(part for part in (_field_text(v) for v in value.values()) if part).strip()
    return str(value).strip()


def _raw_field_text(row: dict[str, Any], names: tuple[str, ...]) -> str | None:
    raw_fields = _parse_raw_fields(row.get("raw_fields"))
    for name in names:
        text_value = _field_text(raw_fields.get(name))
        if text_value:
            return text_value
    return None


def _extract_copy_block(value: Any, start_tag: str, end_tag: str) -> str | None:
    text_value = _clean(value)
    if not text_value:
        return None
    pattern = re.compile(re.escape(start_tag) + r"\s*(.*?)\s*" + re.escape(end_tag), re.S | re.I)
    match = pattern.search(text_value)
    if not match:
        return None
    return match.group(1).strip() or None


def _item_highlights(row: dict[str, Any]) -> str | None:
    for key in ("item_highlights", "highlights"):
        text_value = _clean(row.get(key))
        if text_value:
            return text_value

    raw_value = _raw_field_text(
        row,
        (
            "商品亮点",
            "Item Highlights",
            "Highlights",
            "HIGHLIGHTS",
            "item_highlights",
        ),
    )
    if raw_value:
        return raw_value

    for key in ("safe_copy", "google_copy", "final_description", "final_bullets"):
        block = _extract_copy_block(row.get(key), "[HIGHLIGHTS_START]", "[HIGHLIGHTS_END]")
        if block:
            return block
    return None


def _artwork_done(row: dict[str, Any]) -> bool:
    if _has_value(row.get("content_images_bed")) or _has_value(row.get("content_images")):
        return True
    status = _clean(row.get("image_status"))
    return status in {"已发送", "已完成", "已上传", "完成"}


def _artwork_status(row: dict[str, Any]) -> str:
    if _artwork_done(row):
        return "done"
    required = _to_int(row.get("artwork_required"))
    designer = _clean(row.get("designer"))
    if required == 0:
        return "not_required"
    if required == 1 and not designer:
        return "unassigned"
    if required == 1 and designer:
        return "assigned"
    return "unconfirmed"


def _listing_status(row: dict[str, Any]) -> str:
    if any(_has_value(row.get(key)) for key in ("final_title", "final_bullets", "final_description")):
        return "copy_ready"
    return "draft"


MASTER_UPSERT = text(
    """
    INSERT INTO listing_product_master (
      sku, product_name, main_image_url, developer, supplier_name, purchase_cost,
      listing_status, artwork_status, designer, artwork_required, artwork_required_sets,
      image_completed_sets, image_uploaded_at, final_title, final_item_highlights, final_bullets,
      final_description, search_terms, competitor_asin, competitor_category,
      fs_record_id, source_json, source_synced_at
    )
    VALUES (
      :sku, :product_name, :main_image_url, :developer, :supplier_name, :purchase_cost,
      :listing_status, :artwork_status, :designer, :artwork_required, :artwork_required_sets,
      :image_completed_sets, :image_uploaded_at, :final_title, :final_item_highlights, :final_bullets,
      :final_description, :search_terms, :competitor_asin, :competitor_category,
      :fs_record_id, JSON_OBJECT('fs_data', JSON_EXTRACT(:source_json, '$')), :source_synced_at
    )
    ON DUPLICATE KEY UPDATE
      product_name = COALESCE(product_name, VALUES(product_name)),
      main_image_url = COALESCE(main_image_url, VALUES(main_image_url)),
      developer = COALESCE(developer, VALUES(developer)),
      supplier_name = COALESCE(supplier_name, VALUES(supplier_name)),
      purchase_cost = COALESCE(purchase_cost, VALUES(purchase_cost)),
      designer = COALESCE(VALUES(designer), designer),
      artwork_required = COALESCE(VALUES(artwork_required), artwork_required),
      artwork_required_sets = COALESCE(VALUES(artwork_required_sets), artwork_required_sets),
      image_completed_sets = COALESCE(VALUES(image_completed_sets), image_completed_sets),
      image_uploaded_at = COALESCE(VALUES(image_uploaded_at), image_uploaded_at),
      final_title = COALESCE(final_title, VALUES(final_title)),
      final_item_highlights = COALESCE(final_item_highlights, VALUES(final_item_highlights)),
      final_bullets = COALESCE(final_bullets, VALUES(final_bullets)),
      final_description = COALESCE(final_description, VALUES(final_description)),
      search_terms = COALESCE(search_terms, VALUES(search_terms)),
      competitor_asin = COALESCE(competitor_asin, VALUES(competitor_asin)),
      competitor_category = COALESCE(competitor_category, VALUES(competitor_category)),
      fs_record_id = COALESCE(VALUES(fs_record_id), fs_record_id),
      source_json = JSON_SET(COALESCE(source_json, JSON_OBJECT()), '$.fs_data', JSON_EXTRACT(:source_json, '$')),
      source_synced_at = COALESCE(VALUES(source_synced_at), source_synced_at)
    """
)


COPY_UPSERT = text(
    """
    INSERT INTO listing_copy_versions (
      sku, version_no, source_type, source_record_id, is_current, copy_status,
      title, item_highlights, bullets, description, keywords, google_copy, ai_title, safe_copy,
      competitor_title, competitor_bullets, competitor_description,
      competitor_asin, competitor_category, raw_json, created_by, source_updated_at
    )
    VALUES (
      :sku, 1, 'fs_data', :source_record_id, 1, :copy_status,
      :title, :item_highlights, :bullets, :description, :keywords, :google_copy, :ai_title, :safe_copy,
      :competitor_title, :competitor_bullets, :competitor_description,
      :competitor_asin, :competitor_category, :raw_json, :created_by, :source_updated_at
    )
    ON DUPLICATE KEY UPDATE
      copy_status = VALUES(copy_status),
      title = VALUES(title),
      item_highlights = COALESCE(VALUES(item_highlights), item_highlights),
      bullets = VALUES(bullets),
      description = VALUES(description),
      keywords = VALUES(keywords),
      google_copy = VALUES(google_copy),
      ai_title = VALUES(ai_title),
      safe_copy = VALUES(safe_copy),
      competitor_title = VALUES(competitor_title),
      competitor_bullets = VALUES(competitor_bullets),
      competitor_description = VALUES(competitor_description),
      competitor_asin = VALUES(competitor_asin),
      competitor_category = VALUES(competitor_category),
      raw_json = VALUES(raw_json),
      source_updated_at = VALUES(source_updated_at)
    """
)


TASK_UPSERT = text(
    """
    INSERT INTO listing_artwork_tasks (
      sku, task_status, developer, designer, artwork_required, required_sets,
      completed_sets, image_uploaded_at, assigned_at, confirmed_at, completed_at,
      source_record_id, note, source_json
    )
    VALUES (
      :sku, :task_status, :developer, :designer, :artwork_required, :required_sets,
      :completed_sets, :image_uploaded_at, NULL, :confirmed_at, :completed_at,
      :source_record_id, :note, :source_json
    )
    ON DUPLICATE KEY UPDATE
      task_status = VALUES(task_status),
      developer = VALUES(developer),
      designer = VALUES(designer),
      artwork_required = VALUES(artwork_required),
      required_sets = VALUES(required_sets),
      completed_sets = VALUES(completed_sets),
      image_uploaded_at = VALUES(image_uploaded_at),
      confirmed_at = VALUES(confirmed_at),
      completed_at = VALUES(completed_at),
      source_record_id = VALUES(source_record_id),
      note = VALUES(note),
      source_json = VALUES(source_json)
    """
)


EVENT_UPSERT = text(
    """
    INSERT INTO listing_product_events (
      sku, event_type, source_key, actor, event_title, event_detail, occurred_at
    )
    VALUES (
      :sku, :event_type, :source_key, :actor, :event_title, :event_detail, :occurred_at
    )
    ON DUPLICATE KEY UPDATE
      actor = VALUES(actor),
      event_title = VALUES(event_title),
      event_detail = VALUES(event_detail),
      occurred_at = VALUES(occurred_at)
    """
)


def _fs_data_params(row: dict[str, Any]) -> dict[str, Any]:
    sku = _clean(row.get("sku"))
    record_id = _clean(row.get("record_id")) or sku
    raw_json = _row_json(row)
    task_status = _artwork_status(row)
    image_uploaded_at = row.get("image_uploaded_at")
    return {
        "sku": sku,
        "product_name": _clean(row.get("product_name")),
        "main_image_url": _first_url(row, "main_images", "image_link"),
        "developer": _clean(row.get("developer")),
        "supplier_name": _clean(row.get("supplier_name")),
        "purchase_cost": _to_decimal(row.get("purchase_cost")),
        "listing_status": _listing_status(row),
        "artwork_status": task_status,
        "designer": _clean(row.get("designer")),
        "artwork_required": _to_int(row.get("artwork_required")),
        "artwork_required_sets": _to_int(row.get("artwork_required_sets")),
        "image_completed_sets": _to_int(row.get("image_completed_sets")),
        "image_uploaded_at": image_uploaded_at,
        "final_title": _clean(row.get("final_title")),
        "final_item_highlights": _item_highlights(row),
        "final_bullets": _clean(row.get("final_bullets")),
        "final_description": _clean(row.get("final_description")),
        "search_terms": _clean(row.get("search_terms"))
        or _clean(row.get("final_keywords"))
        or _clean(row.get("search_keywords")),
        "competitor_asin": _clean(row.get("competitor_asin")),
        "competitor_category": _clean(row.get("competitor_category")),
        "fs_record_id": record_id,
        "source_json": raw_json,
        "source_synced_at": _source_time(row),
        "source_record_id": record_id,
        "copy_status": _clean(row.get("copy_status")),
        "title": _clean(row.get("final_title")),
        "item_highlights": _item_highlights(row),
        "bullets": _clean(row.get("final_bullets")),
        "description": _clean(row.get("final_description")),
        "keywords": _clean(row.get("search_terms"))
        or _clean(row.get("final_keywords"))
        or _clean(row.get("search_keywords")),
        "google_copy": _clean(row.get("google_copy")),
        "ai_title": _clean(row.get("ai_title")),
        "safe_copy": _clean(row.get("safe_copy")),
        "competitor_title": _clean(row.get("competitor_title")),
        "competitor_bullets": _clean(row.get("competitor_bullets")),
        "competitor_description": _clean(row.get("competitor_description")),
        "raw_json": raw_json,
        "created_by": _clean(row.get("developer")),
        "source_updated_at": _source_time(row),
        "task_status": task_status,
        "required_sets": _to_int(row.get("artwork_required_sets")),
        "completed_sets": _to_int(row.get("image_completed_sets")),
        "confirmed_at": row.get("artwork_required_updated_at"),
        "completed_at": image_uploaded_at if task_status == "done" else None,
        "note": _clean(row.get("image_status")),
    }


def _flush_images(conn, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    conn.execute(IMAGE_INSERT, rows)
    count = len(rows)
    rows.clear()
    return count


def _sync_fs_images(conn, fs_rows: list[dict[str, Any]], batch_size: int = 1000) -> int:
    processed = 0
    batch: list[dict[str, Any]] = []
    for row in fs_rows:
        sku = _clean(row.get("sku"))
        if not sku:
            continue
        sources = [
            ("main", row.get("main_images"), 1),
            ("main", row.get("image_link"), 1),
            ("artwork", row.get("content_images_bed"), 0),
            ("content", row.get("content_images"), 0),
            ("keyword", row.get("keyword_screenshot"), 0),
            ("keyword", row.get("keyword_screenshot2"), 0),
        ]
        for image_type, raw, is_primary in sources:
            for order, url in enumerate(_iter_urls(raw)):
                batch.append(
                    {
                        "sku": sku,
                        "image_type": image_type,
                        "image_url_hash": _hash_url(url),
                        "image_url": url,
                        "source_url": url,
                        "provider": _provider(url),
                        "file_token": None,
                        "image_md5": None,
                        "file_name": None,
                        "file_size": None,
                        "content_type": None,
                        "status": "success",
                        "sort_order": order,
                        "is_primary": is_primary,
                        "source_table": "fs_data",
                        "source_id": str(row.get("id")),
                        "uploaded_by": _clean(row.get("designer")),
                        "uploaded_at": row.get("image_uploaded_at"),
                    }
                )
                if len(batch) >= batch_size:
                    processed += _flush_images(conn, batch)
    processed += _flush_images(conn, batch)
    return processed


def _sync_upload_images(conn, upload_rows: list[dict[str, Any]], batch_size: int = 1000) -> int:
    processed = 0
    batch: list[dict[str, Any]] = []
    for row in upload_rows:
        sku = _clean(row.get("sku"))
        url = _clean(row.get("imgbed_url")) or _clean(row.get("source_url"))
        if not sku or not url:
            continue
        batch.append(
            {
                "sku": sku,
                "image_type": "artwork",
                "image_url_hash": _hash_url(url),
                "image_url": url,
                "source_url": _clean(row.get("source_url")),
                "provider": _provider(url),
                "file_token": _clean(row.get("file_token")),
                "image_md5": _clean(row.get("image_md5")),
                "file_name": _clean(row.get("file_name")),
                "file_size": _to_int(row.get("file_size")),
                "content_type": _clean(row.get("content_type")),
                "status": _clean(row.get("status")),
                "sort_order": 0,
                "is_primary": 0,
                "source_table": "fs_image_uploads",
                "source_id": str(row.get("id")),
                "uploaded_by": None,
                "uploaded_at": row.get("uploaded_at"),
            }
        )
        if len(batch) >= batch_size:
            processed += _flush_images(conn, batch)
    processed += _flush_images(conn, batch)
    return processed


def _gap_summary(conn) -> dict[str, int]:
    fs_rows = conn.execute(
        text("SELECT id, sku, record_id FROM fs_data WHERE sku IS NOT NULL AND TRIM(sku) <> ''")
    ).mappings().all()
    fs_skus = {_clean(row["sku"]) for row in fs_rows if _clean(row["sku"])}
    master_skus = {
        _clean(row["sku"])
        for row in conn.execute(
            text("SELECT sku FROM listing_product_master WHERE sku IS NOT NULL AND TRIM(sku) <> ''")
        ).mappings()
        if _clean(row["sku"])
    }
    copy_keys = {
        (_clean(row["sku"]), _clean(row["source_record_id"]))
        for row in conn.execute(
            text("SELECT sku, source_record_id FROM listing_copy_versions WHERE source_type='fs_data'")
        ).mappings()
    }
    task_skus = {
        _clean(row["sku"])
        for row in conn.execute(
            text("SELECT sku FROM listing_artwork_tasks WHERE sku IS NOT NULL AND TRIM(sku) <> ''")
        ).mappings()
        if _clean(row["sku"])
    }
    event_keys = {
        _clean(row["source_key"])
        for row in conn.execute(
            text("SELECT source_key FROM listing_product_events WHERE event_type='FS_DATA_SYNC'")
        ).mappings()
    }
    return {
        "fs_data_rows": len(fs_rows),
        "fs_data_distinct_sku": len(fs_skus),
        "missing_master": len(fs_skus - master_skus),
        "missing_copy": sum(
            1
            for row in fs_rows
            if (_clean(row["sku"]), _clean(row.get("record_id")) or _clean(row["sku"])) not in copy_keys
        ),
        "missing_task": sum(1 for row in fs_rows if _clean(row["sku"]) not in task_skus),
        "missing_event": sum(1 for row in fs_rows if f"fs_data:{row['id']}" not in event_keys),
    }


def run() -> dict[str, Any]:
    engine = get_db_engine()
    with engine.begin() as conn:
        ensure_schema_columns(conn)
        before = _gap_summary(conn)
        fs_rows = [
            dict(row)
            for row in conn.execute(
                text("SELECT * FROM fs_data WHERE sku IS NOT NULL AND TRIM(sku) <> ''")
            ).mappings()
        ]
        upload_rows = [
            dict(row)
            for row in conn.execute(
                text("SELECT * FROM fs_image_uploads WHERE sku IS NOT NULL AND TRIM(sku) <> ''")
            ).mappings()
        ]

        from listing.services.artwork_legacy_guard import unmanaged_rows
        
        _, protected = unmanaged_rows(conn, [*fs_rows, *upload_rows])
        protected_set = set(protected)
        fs_rows = [row for row in fs_rows if _clean(row.get("sku")) not in protected_set]
        upload_rows = [row for row in upload_rows if _clean(row.get("sku")) not in protected_set]

        for row in fs_rows:
            params = _fs_data_params(row)
            if not params["sku"]:
                continue
            conn.execute(MASTER_UPSERT, params)
            conn.execute(COPY_UPSERT, params)
            conn.execute(TASK_UPSERT, params)
            conn.execute(
                EVENT_UPSERT,
                {
                    "sku": params["sku"],
                    "event_type": "FS_DATA_SYNC",
                    "source_key": f"fs_data:{row.get('id')}",
                    "actor": params["developer"] or "fs_data",
                    "event_title": "Legacy Feishu row sync",
                    "event_detail": params["source_json"],
                    "occurred_at": params["source_updated_at"],
                },
            )

        for row in upload_rows:
            sku = _clean(row.get("sku"))
            if not sku:
                continue
            raw_json = _row_json(row)
            conn.execute(
                EVENT_UPSERT,
                {
                    "sku": sku,
                    "event_type": "ARTWORK_UPLOAD",
                    "source_key": f"fs_image_uploads:{row.get('id')}",
                    "actor": "artwork_upload",
                    "event_title": "Legacy artwork image upload",
                    "event_detail": raw_json,
                    "occurred_at": row.get("uploaded_at") or row.get("updated_at") or row.get("created_at"),
                },
            )

        fs_image_rows = _sync_fs_images(conn, fs_rows)
        upload_image_rows = _sync_upload_images(conn, upload_rows)
        conn.execute(
            text(
                """
                UPDATE listing_copy_versions fs
                JOIN (
                  SELECT DISTINCT sku
                  FROM listing_copy_versions
                  WHERE source_type <> 'fs_data' AND is_current = 1
                ) newer ON newer.sku = fs.sku
                SET fs.is_current = 0
                WHERE fs.source_type = 'fs_data'
                """
            )
        )
        after = _gap_summary(conn)
    return {
        "target": {k: get_listing_db_config().get(k) for k in ("host", "port", "database", "username")},
        "before": before,
        "protected_skus": protected,
        "after": after,
        "processed_fs_rows": len(fs_rows),
        "processed_upload_rows": len(upload_rows),
        "processed_fs_image_rows": fs_image_rows,
        "processed_upload_image_rows": upload_image_rows,
    }


def main() -> None:
    print(json.dumps(run(), ensure_ascii=False, indent=2, default=_json_default))


if __name__ == "__main__":
    main()
