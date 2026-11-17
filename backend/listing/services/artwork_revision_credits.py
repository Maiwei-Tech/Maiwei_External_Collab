"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from listing.services.artwork_workload import factor_sql
from listing.constants import business_line_filter_sql

from contextlib import nullcontext
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

TABLE = "listing_artwork_revision_credits"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  sku VARCHAR(64) NOT NULL,
  designer VARCHAR(64) NOT NULL,
  sets DECIMAL(12,3) NOT NULL,
  credited_at DATETIME NOT NULL,
  note VARCHAR(255) NULL,
  created_by VARCHAR(64) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_designer_time (designer, credited_at),
  KEY idx_sku (sku)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False


def ensure_table(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True


def _ensure_conn(conn: Any) -> None:
    """读路径兜底建表(统计函数只拿得到 conn;CREATE TABLE IF NOT EXISTS 幂等)。"""
    global _ensured
    if _ensured:
        return
    conn.execute(text(_CREATE_SQL))
    _ensured = True


def add_credit(
    engine: Engine,
    *,
    sku: str,
    designer: str,
    sets: float,
    note: str = "",
    operator: str = "",
    credited_at: Optional[str] = None,
    connection: Optional[Connection] = None,
) -> Dict[str, Any]:
    """记一笔跨人修图计套 + REVISION_CREDIT 审计事件。credited_at 空 → NOW。

    A supplied connection owns the transaction; its caller ensures the table
    before beginning and invalidates caches after committing.
    """
    owns_connection = connection is None
    if owns_connection:
        ensure_table(engine)
    sku_n = str(sku or "").strip()
    designer_n = str(designer or "").strip()
    sets_v = float(sets)
    if not sku_n or not designer_n or sets_v <= 0:
        raise ValueError("sku / designer / sets(>0) 均必填")
    import json as _json
    with (engine.begin() if owns_connection else nullcontext(connection)) as conn:
        conn.execute(text(
            f"INSERT INTO {TABLE} (sku, designer, sets, credited_at, note, created_by) "
            "VALUES (:sku, :designer, :sets, COALESCE(:at, NOW()), :note, :by)"),
            {"sku": sku_n, "designer": designer_n, "sets": sets_v,
             "at": credited_at, "note": (note or "")[:255] or None,
             "by": (operator or "")[:64] or None})
        conn.execute(text(
            "INSERT INTO listing_product_events "
            "(sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
            "VALUES (:sku, 'REVISION_CREDIT', CONCAT('rev_credit:', :sku, ':', UUID()), "
            ":actor, '跨人修图计套', :detail, NOW())"),
            {"sku": sku_n, "actor": operator or "unknown",
             "detail": _json.dumps({"designer": designer_n, "sets": sets_v, "note": note},
                                   ensure_ascii=False)})
    if owns_connection:
        try:
            from listing.services.artwork_dashboard import clear_artwork_caches, clear_artwork_quota_cache
            clear_artwork_caches()
            clear_artwork_quota_cache()
        except Exception:
            pass
    return {"ok": True, "sku": sku_n, "designer": designer_n, "sets": sets_v}


def credit_cards_by_designer(
    conn: Any,
    *,
    start_dt: Any,
    next_dt: Any,
    designer: str = "",
    ph_only: bool = False,
    business_line: str = "",
) -> Dict[str, List[Dict[str, Any]]]:
    """[start_dt, next_dt) 窗口内的修图计套卡,按美工归集。

    卡片形状与完成明细同构(sku/productName/developer/completedSets/completedAt),
    额外带 isRevisionCredit=True(前端标「改图」徽章;绩效报表靠它防与自身注入双计)。
    """
    _ensure_conn(conn)
    conds = ["c.credited_at >= :start", "c.credited_at < :next",
             business_line_filter_sql("c.sku", business_line)]
    params: Dict[str, Any] = {"start": start_dt, "next": next_dt}
    if str(designer or "").strip():
        conds.append("TRIM(c.designer) = :designer")
        params["designer"] = str(designer).strip()
    if ph_only:
        conds.append(business_line_filter_sql("c.sku", "puhuo"))
    rows = conn.execute(text(f"""
        SELECT c.sku, TRIM(c.designer) AS designer, c.sets * {factor_sql()} AS sets, c.credited_at, c.note,
               COALESCE(m.product_name, '') AS product_name,
               TRIM(COALESCE(m.developer, '')) AS developer,
               m.main_image_url AS main_image
        FROM {TABLE} c
        LEFT JOIN listing_artwork_tasks t ON t.sku = c.sku
        LEFT JOIN listing_product_master m ON m.sku = c.sku
        WHERE {' AND '.join(conds)}
        ORDER BY c.credited_at DESC
    """), params).mappings().all()
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        ca = r["credited_at"]
        out.setdefault(str(r["designer"]), []).append({
            "sku": r["sku"],
            "productName": f"{r['product_name'] or r['sku']}(改图)",
            "developer": r["developer"] or "-",
            "supplierName": "",
            "mainImage": r["main_image"],
            "completedAt": ca.isoformat() if hasattr(ca, "isoformat") else str(ca or ""),
            "completedSets": float(r["sets"] or 0),
            "artworkImageCount": 0,
            "isComboGroup": False,
            "isRevisionCredit": True,
            "creditNote": r["note"] or "",
            "memberSkus": [r["sku"]],
        })
    return out


def credits_sum_by_designer(
    conn: Any, *, start_dt: Any, next_dt: Any, ph_only: bool = False,
) -> Dict[str, float]:
    _ensure_conn(conn)
    conds = ["c.credited_at >= :start", "c.credited_at < :next"]
    if ph_only:
        conds.append(business_line_filter_sql("c.sku", "puhuo"))
    rows = conn.execute(text(
        f"SELECT TRIM(c.designer) AS d, COALESCE(SUM(c.sets * {factor_sql()}), 0) AS s FROM {TABLE} c "
        "LEFT JOIN listing_artwork_tasks t ON t.sku = c.sku "
        f"WHERE {' AND '.join(conds)} GROUP BY TRIM(c.designer)"),
        {"start": start_dt, "next": next_dt}).all()
    return {str(d): float(s or 0) for d, s in rows if d}
