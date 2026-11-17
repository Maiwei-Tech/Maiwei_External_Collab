"""审图台 Listing 文案「manual 覆盖层」读写。

落点:listing_copy_versions(source_type='manual', source_record_id='portal', is_current=1=生效)。
读取「有效文案」= manual 覆盖优先,否则飞书镜像(listing_product_master.final_* / 通用 cv)。
飞书同步只写 source_type='fs_data',永不碰 manual 行。bullets/highlights 以换行串存、读出切数组。
"""
from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.constants import (
    LISTING_COPY_VERSIONS_TABLE as LCV,
    LISTING_PRODUCT_MASTER_TABLE as M,
)

_MANUAL_RECORD_ID = "portal"


def _lines(value: Any) -> List[str]:
    if value is None:
        return []
    return [s.strip() for s in str(value).split("\n") if s.strip()]


def _join(items: Any) -> str:
    if isinstance(items, list):
        return "\n".join(str(x).strip() for x in items if str(x).strip())
    return str(items or "").strip()


def _read_feishu_base(engine: Engine, sku: str) -> Dict[str, Any]:
    """飞书镜像(不含 manual)的有效原文:master.final_* 优先,通用 cv 兜底。"""
    sql = text(
        f"""
        SELECT COALESCE(m.final_title, cv.title) AS title,
               COALESCE(m.final_bullets, cv.bullets) AS bullets,
               COALESCE(m.final_item_highlights, cv.item_highlights) AS highlights
        FROM {M} m
        LEFT JOIN {LCV} cv
          ON cv.sku = m.sku COLLATE utf8mb4_0900_ai_ci
         AND cv.is_current = 1 AND cv.source_type <> 'manual'
        WHERE m.sku = :sku
        LIMIT 1
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"sku": sku}).mappings().first()
    if not row:
        return {"title": "", "bullets": [], "highlights": []}
    return {
        "title": str(row.get("title") or "").strip(),
        "bullets": _lines(row.get("bullets")),
        "highlights": _lines(row.get("highlights")),
    }


def _read_manual(engine: Engine, sku: str) -> Dict[str, Any] | None:
    sql = text(
        f"""
        SELECT title, bullets, item_highlights
        FROM {LCV}
        WHERE sku = :sku AND source_type = 'manual'
          AND source_record_id = :rid AND is_current = 1
        LIMIT 1
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql, {"sku": sku, "rid": _MANUAL_RECORD_ID}).mappings().first()
    return dict(row) if row else None


def get_effective_copy(engine: Engine, sku: str) -> Dict[str, Any]:
    sku = (sku or "").strip()
    base = _read_feishu_base(engine, sku)
    manual = _read_manual(engine, sku)
    if manual is not None:
        return {
            "title": str(manual.get("title") or "").strip(),
            "bullets": _lines(manual.get("bullets")),
            "highlights": _lines(manual.get("item_highlights")),
            "overridden": True,
            "feishu": base,
        }
    return {
        "title": base["title"],
        "bullets": base["bullets"],
        "highlights": base["highlights"],
        "overridden": False,
        "feishu": base,
    }


def save_override(
    engine: Engine, sku: str, *, title: Any, bullets: Any, highlights: Any, by: str
) -> Dict[str, Any]:
    sku = (sku or "").strip()
    sql = text(
        f"""
        INSERT INTO {LCV}
            (sku, version_no, source_type, source_record_id, is_current,
             title, bullets, item_highlights, created_by, created_at, updated_at)
        VALUES
            (:sku, 1, 'manual', :rid, 1, :title, :bullets, :highlights, :by, NOW(), NOW())
        ON DUPLICATE KEY UPDATE
            title = VALUES(title),
            bullets = VALUES(bullets),
            item_highlights = VALUES(item_highlights),
            is_current = 1,
            created_by = VALUES(created_by),
            updated_at = NOW()
        """
    )
    with engine.begin() as conn:
        conn.execute(
            sql,
            {
                "sku": sku,
                "rid": _MANUAL_RECORD_ID,
                "title": _join(title),
                "bullets": _join(bullets),
                "highlights": _join(highlights),
                "by": (by or "").strip(),
            },
        )
    return get_effective_copy(engine, sku)


def restore_feishu(engine: Engine, sku: str) -> Dict[str, Any]:
    sku = (sku or "").strip()
    sql = text(
        f"""
        UPDATE {LCV} SET is_current = 0, updated_at = NOW()
        WHERE sku = :sku AND source_type = 'manual' AND source_record_id = :rid
        """
    )
    with engine.begin() as conn:
        conn.execute(sql, {"sku": sku, "rid": _MANUAL_RECORD_ID})
    return get_effective_copy(engine, sku)
