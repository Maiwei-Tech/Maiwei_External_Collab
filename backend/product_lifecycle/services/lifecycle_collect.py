
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import inspect, text

from product_lifecycle.services.clearance_evidence import CONFIRMED_CLEARANCE_AT_SQL

MILESTONE_KINDS = [
    "opened", "po_created", "po_arrived", "copy_done", "artwork_done",
    "listed", "shipped", "fba_in", "ad_on", "first_order",
    
    "restock", "clearance",
]


KIND_LABELS = {
    "opened": "开品", "po_created": "采购下单", "po_arrived": "采购到货",
    "copy_done": "文案产出", "artwork_done": "美工出图", "listed": "上架",
    "shipped": "头程发货", "fba_in": "FBA 到货", "ad_on": "开广告",
    "first_order": "首单",
    "restock": "补货", "clearance": "清仓",
}

_HEAD = ("INSERT INTO plc_milestone "
         "(sku, kind, occurred_at, confidence, ref_table, ref_id, computed_at)")
_TAIL = ("ON DUPLICATE KEY UPDATE occurred_at=VALUES(occurred_at), "
         "confidence=VALUES(confidence), ref_table=VALUES(ref_table), "
         "ref_id=VALUES(ref_id), computed_at=VALUES(computed_at)")




_TAIL_MIN = ("ON DUPLICATE KEY UPDATE "
             "ref_id = IF(VALUES(occurred_at) < occurred_at, VALUES(ref_id), ref_id), "
             "occurred_at = LEAST(occurred_at, VALUES(occurred_at)), "
             "confidence=VALUES(confidence), ref_table=VALUES(ref_table), "
             "computed_at=VALUES(computed_at)")



_TAIL_FBA_FIRST = ("ON DUPLICATE KEY UPDATE "
                   "ref_id=IF(VALUES(occurred_at) < occurred_at, VALUES(ref_id), ref_id), "
                   "ref_table=IF(VALUES(occurred_at) < occurred_at, VALUES(ref_table), ref_table), "
                   "confidence=IF(VALUES(occurred_at) < occurred_at, VALUES(confidence), confidence), "
                   "occurred_at=LEAST(occurred_at, VALUES(occurred_at)), "
                   "computed_at=VALUES(computed_at)")

_FBA_ARCHIVE_SQL = f"""
    {_HEAD}
    SELECT a.sku, 'fba_in', MIN(a.first_fba_positive_at), 1,
           'fba_first_available_archive', MIN(a.msku), NOW()
    FROM fba_first_available_archive a
    WHERE a.first_fba_positive_at IS NOT NULL
      AND a.sku IS NOT NULL AND TRIM(a.sku) <> ''
    GROUP BY a.sku
    {_TAIL_FBA_FIRST}
"""



COLLECTORS: Dict[str, str] = {

    
    "opened": f"""
        {_HEAD}
        SELECT p.sku, 'opened', FROM_UNIXTIME(p.create_time), 1, 'productList', p.id, NOW()
        FROM productList p
        WHERE p.create_time > 0 AND p.sku IS NOT NULL AND TRIM(p.sku) <> ''
        {_TAIL}
    """,

    
    
    
    
    
    "po_created": f"""
        {_HEAD}
        SELECT g.sku, 'po_created', MIN(g.create_time), 3, 'caigoudan',
               MIN(g.order_sn), NOW()
        FROM caigoudan g
        WHERE g.sku IS NOT NULL AND TRIM(g.sku) <> '' AND g.create_time IS NOT NULL
        GROUP BY g.sku
        {_TAIL}
    """,

    
    
    
    
    
    "po_arrived_proxy": f"""
        {_HEAD}
        SELECT g.sku, 'po_arrived', MIN(g.update_time), 3, 'caigoudan.update_time',
               MIN(g.order_sn), NOW()
        FROM caigoudan g
        WHERE g.sku IS NOT NULL AND TRIM(g.sku) <> ''
          AND g.status_shipped_text = '全部到货'
          AND g.update_time IS NOT NULL
          AND g.update_time > g.create_time
        GROUP BY g.sku
        {_TAIL}
    """,

    
    
    "po_arrived": f"""
        {_HEAD}
        SELECT g.sku, 'po_arrived', MIN(tc.delivered_at), 1, 'caigoudan+track',
               MIN(g.logistics_order_no), NOW()
        FROM caigoudan g
        JOIN logistics_track_cache tc
          ON tc.tracking_no = g.logistics_order_no COLLATE utf8mb4_0900_ai_ci
        WHERE g.sku IS NOT NULL AND TRIM(g.sku) <> ''
          AND tc.delivered_at IS NOT NULL
        GROUP BY g.sku
        {_TAIL}
    """,

    
    "copy_done": f"""
        {_HEAD}
        SELECT v.sku, 'copy_done', MIN(v.created_at), 1, 'listing_copy_versions',
               MIN(v.id), NOW()
        FROM listing_copy_versions v
        WHERE v.sku IS NOT NULL AND TRIM(v.sku) <> ''
        GROUP BY v.sku
        {_TAIL}
    """,

    
    "artwork_done": f"""
        {_HEAD}
        SELECT t.sku, 'artwork_done', MIN(t.image_uploaded_at), 1, 'listing_artwork_tasks',
               MIN(t.id), NOW()
        FROM listing_artwork_tasks t
        WHERE t.image_uploaded_at IS NOT NULL AND t.sku IS NOT NULL AND TRIM(t.sku) <> ''
        GROUP BY t.sku
        {_TAIL}
    """,

    
    
    
    
    
    
    
    
    
    
    "listed_lingxing": f"""
        {_HEAD}
        SELECT l.local_sku, 'listed', MIN(l.listing_date), 1, 'listing.listing_date',
               MIN(l.asin), NOW()
        FROM listing l
        WHERE l.listing_date IS NOT NULL AND l.listing_date <= CURDATE()
          AND l.local_sku IS NOT NULL AND TRIM(l.local_sku) <> ''
        GROUP BY l.local_sku
        {_TAIL_MIN}
    """,
    "listed": f"""
        {_HEAD}
        SELECT n.SKU, 'listed', MIN(n.Listing_date), 1, 'new_product', MIN(n.ASIN), NOW()
        FROM new_product n
        WHERE n.Listing_date IS NOT NULL AND n.SKU IS NOT NULL AND TRIM(n.SKU) <> ''
        GROUP BY n.SKU
        {_TAIL_MIN}
    """,
    
    
    "listed_spapi": f"""
        {_HEAD}
        SELECT COALESCE(l.local_sku, m.sku), 'listed', MIN(e.created_at), 1,
               'amazon_listing_submission_events', MIN(e.asin), NOW()
        FROM amazon_listing_submission_events e
        LEFT JOIN (SELECT seller_sku, MIN(local_sku) AS local_sku FROM listing
                   WHERE local_sku IS NOT NULL AND TRIM(local_sku) <> ''
                   GROUP BY seller_sku) l
          ON l.seller_sku = e.sku COLLATE utf8mb4_0900_ai_ci
        LEFT JOIN listing_product_master m ON m.sku = e.sku COLLATE utf8mb4_0900_ai_ci
        WHERE e.ok = 1 AND e.sku IS NOT NULL AND TRIM(e.sku) <> ''
          AND COALESCE(l.local_sku, m.sku) IS NOT NULL
        GROUP BY COALESCE(l.local_sku, m.sku)
        {_TAIL_MIN}
    """,

    
    
    "shipped": f"""
        {_HEAD}
        SELECT d.sku_code, 'shipped', MIN(d.delivery_date), 1, 'sku_details',
               MIN(d.serial_number), NOW()
        FROM sku_details d
        WHERE d.delivery_date IS NOT NULL AND d.sku_code IS NOT NULL AND TRIM(d.sku_code) <> ''
        GROUP BY d.sku_code
        {_TAIL}
    """,

    
    
    
    
    
    "fba_in": f"""
        {_HEAD}
        SELECT h.sku, 'fba_in', MIN(h.time), 1, 'fba_history', MIN(h.msku), NOW()
        FROM fba_history h
        WHERE h.time >= :ws AND h.time < :we
          AND h.fba_available > 0 AND h.sku IS NOT NULL AND TRIM(h.sku) <> ''
        GROUP BY h.sku
        {_TAIL_FBA_FIRST}
    """,

    
    
    
    
    
    
    
    "ad_on": f"""
        {_HEAD}
        SELECT l.local_sku, 'ad_on', MIN(r.report_date), 3, 'sp_report_daily',
               MIN(r.sku), NOW()
        FROM sp_report_daily r
        JOIN (SELECT seller_sku, MIN(local_sku) AS local_sku FROM listing
              WHERE local_sku IS NOT NULL AND TRIM(local_sku) <> ''
              GROUP BY seller_sku) l
          ON l.seller_sku = r.sku COLLATE utf8mb4_0900_ai_ci
        WHERE r.impressions > 0 AND r.sku IS NOT NULL AND TRIM(r.sku) <> ''
        GROUP BY l.local_sku
        {_TAIL_MIN}
    """,

}








COLLECTORS["first_order_lingxing"] = f"""
    {_HEAD}
    SELECT l.local_sku, 'first_order', MIN(l.first_order_time), 1,
           'listing.first_order_time', MIN(l.asin), NOW()
    FROM listing l
    WHERE l.first_order_time REGEXP '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}'
      AND l.local_sku IS NOT NULL AND TRIM(l.local_sku) <> ''
    GROUP BY l.local_sku
    {_TAIL_MIN}
"""

for _yr in (2024, 2025, 2026):
    COLLECTORS[f"first_order_{_yr}"] = f"""
        {_HEAD}
        SELECT s.sku, 'first_order', MIN(s.order_date), 1, 'product_daily_sales',
               MIN(s.asin), NOW()
        FROM product_daily_sales s
        WHERE s.sales_quantity > 0 AND s.sku IS NOT NULL AND TRIM(s.sku) <> ''
          AND s.order_date >= '{_yr}-01-01' AND s.order_date < '{_yr + 1}-01-01'
        GROUP BY s.sku
        {_TAIL_MIN}
    """






FBA_IN_LOOKBACK_DAYS = 14


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(str(value)).date()


def _fba_in_days(watermark: Optional[datetime], first_data: Optional[datetime],
                 today: date) -> List[date]:
    """要重扫的日子。watermark = 上次写入 fba_in 的时间;first_data = fba_history 最早快照。"""
    if watermark is not None:
        start = min(today - timedelta(days=FBA_IN_LOOKBACK_DAYS),
                    _as_date(watermark) - timedelta(days=3))
    elif first_data is not None:
        start = _as_date(first_data)
    else:
        return []
    return [start + timedelta(days=i) for i in range((today - start).days + 1)]


def _collect_fba_in(
    engine, today: Optional[date] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    today = today or date.today()
    t0 = time.time()
    try:
        with engine.connect() as conn:
            
            archive_exists = (
                inspect(conn).has_table("fba_first_available_archive")
                if getattr(conn, "dialect", None) is not None else False
            )
            watermark = conn.execute(text(
                "SELECT MAX(computed_at) FROM plc_milestone WHERE kind = 'fba_in'"
            )).scalar()
            first_data = None if watermark else conn.execute(text(
                "SELECT MIN(time) FROM fba_history"
            )).scalar()
    except Exception as exc:                                    # noqa: BLE001
        return None, [{"collector": "fba_in",
                       "error": f"{type(exc).__name__}: {exc}"[:300],
                       "seconds": round(time.time() - t0, 1)}]

    rows = 0
    errors: List[Dict[str, Any]] = []
    if archive_exists:
        try:
            
            
            with engine.begin() as conn:
                conn.execute(text("SET SESSION innodb_lock_wait_timeout = 120"))
                rows += conn.execute(text(_FBA_ARCHIVE_SQL)).rowcount or 0
        except Exception as exc:                                # noqa: BLE001
            return None, [{"collector": "fba_in",
                           "error": f"{type(exc).__name__}: {exc}"[:300],
                           "seconds": round(time.time() - t0, 1)}]

    for day in _fba_in_days(watermark, first_data, today):
        t1 = time.time()
        try:
            with engine.begin() as conn:
                conn.execute(text("SET SESSION innodb_lock_wait_timeout = 120"))
                res = conn.execute(text(COLLECTORS["fba_in"]),
                                   {"ws": day, "we": day + timedelta(days=1)})
            rows += res.rowcount or 0
        except Exception as exc:                                # noqa: BLE001
            errors.append({"collector": "fba_in", "window": day.isoformat(),
                           "error": f"{type(exc).__name__}: {exc}"[:300],
                           "seconds": round(time.time() - t1, 1)})
    return {"collector": "fba_in", "rows": rows, "seconds": round(time.time() - t0, 1)}, errors










COLLECTORS["restock"] = f"""
    INSERT INTO plc_milestone
      (sku, kind, occurred_at, confidence, ref_table, ref_id, payload_json, computed_at)
    SELECT d.sku_code, 'restock', MIN(d.delivery_date), 1, 'sku_details(首单后)',
           MIN(d.serial_number),
           JSON_OBJECT('rounds', COUNT(DISTINCT d.serial_number),
                       'lastAt', DATE_FORMAT(MAX(d.delivery_date), '%Y-%m-%d'),
                       'dates', GROUP_CONCAT(DISTINCT DATE_FORMAT(d.delivery_date, '%Y-%m-%d')
                                             ORDER BY d.delivery_date SEPARATOR ','),
                       'events', GROUP_CONCAT(DISTINCT CONCAT(
                           DATE_FORMAT(d.delivery_date, '%Y-%m-%d'), '|', d.serial_number)
                           ORDER BY d.delivery_date, d.serial_number SEPARATOR ',')),
           NOW()
    FROM sku_details d
    JOIN plc_milestone fo
      ON fo.sku = d.sku_code COLLATE utf8mb4_0900_ai_ci AND fo.kind = 'first_order'
    WHERE d.delivery_date IS NOT NULL
      AND d.sku_code IS NOT NULL AND TRIM(d.sku_code) <> ''
      AND d.delivery_date > DATE(fo.occurred_at)
    GROUP BY d.sku_code
    ON DUPLICATE KEY UPDATE occurred_at=VALUES(occurred_at),
      confidence=VALUES(confidence), ref_table=VALUES(ref_table),
      ref_id=VALUES(ref_id), payload_json=VALUES(payload_json),
      computed_at=VALUES(computed_at)
"""





COLLECTORS["clearance"] = f"""
    {_HEAD}
    SELECT ranked.local_sku, 'clearance', ranked.confirmed_at, 1,
           'clearance_item', ranked.id, NOW()
    FROM (
        SELECT evidence.*, ROW_NUMBER() OVER (
            PARTITION BY evidence.local_sku ORDER BY evidence.confirmed_at, evidence.id
        ) AS position_in_sku
        FROM (
            SELECT ci.id, COALESCE(NULLIF(l.local_sku, ''), ci.local_sku) AS local_sku,
                   {CONFIRMED_CLEARANCE_AT_SQL} AS confirmed_at
            FROM clearance_item ci
            LEFT JOIN amz_shop_list s ON s.Shop_Name = ci.shop
            LEFT JOIN listing l ON l.sid = CAST(s.sid AS CHAR) COLLATE utf8mb4_0900_ai_ci
                               AND l.seller_sku = ci.seller_sku AND l.asin = ci.asin
            WHERE ci.entered_at IS NOT NULL
        ) evidence
        WHERE evidence.confirmed_at IS NOT NULL
          AND evidence.local_sku IS NOT NULL AND TRIM(evidence.local_sku) <> ''
    ) ranked
    WHERE ranked.position_in_sku = 1
    {_TAIL_MIN}
"""









BOUNDARY_SQL = """
UPDATE plc_milestone m
JOIN (SELECT kind, MIN(occurred_at) AS floor_at
      FROM plc_milestone WHERE kind IN ('fba_in','shipped','ad_on') GROUP BY kind) f
  ON f.kind = m.kind
SET m.confidence = 4
WHERE m.kind IN ('fba_in','shipped','ad_on')
  AND m.occurred_at < DATE_ADD(f.floor_at, INTERVAL 3 DAY)
"""






BOUNDARY_OPENED_SQL = """
UPDATE plc_milestone o
JOIN plc_milestone f ON f.sku = o.sku AND f.kind = 'first_order'
SET o.confidence = 4
WHERE o.kind = 'opened' AND f.occurred_at < o.occurred_at
"""







PURGE_ORPHAN_SQL = """
DELETE m FROM plc_milestone m
LEFT JOIN productList p            ON p.sku  = m.sku COLLATE utf8mb4_0900_ai_ci
LEFT JOIN listing_product_master lm ON lm.sku = m.sku COLLATE utf8mb4_0900_ai_ci
WHERE p.sku IS NULL AND lm.sku IS NULL
"""
PURGE_ORPHAN_TIMELINE_SQL = """
DELETE t FROM plc_timeline t
LEFT JOIN plc_milestone m ON m.sku = t.sku
WHERE m.sku IS NULL
"""


def purge_orphans(engine) -> Dict[str, int]:
    """清掉挂不到任何产品的里程碑和时间轴行。返回各自删除条数。"""
    with engine.begin() as conn:
        a = conn.execute(text(PURGE_ORPHAN_SQL)).rowcount or 0
        b = conn.execute(text(PURGE_ORPHAN_TIMELINE_SQL)).rowcount or 0
    return {"milestones": a, "timelines": b}


def mark_boundaries(engine) -> int:
    """把落在数据源起点上的锚点标成「数据边界」。返回标记条数。"""
    n = 0
    with engine.begin() as conn:
        n += conn.execute(text(BOUNDARY_SQL)).rowcount or 0
        n += conn.execute(text(BOUNDARY_OPENED_SQL)).rowcount or 0
    return n


def collect(engine, only: List[str] = None) -> Dict[str, Any]:
    """跑采集。返回每个采集器的行数与耗时;失败的记进 errors 不中断。"""
    names = [n for n in COLLECTORS if not only or n in only]
    stats: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for name in names:
        if name == "fba_in":
            stat, window_errors = _collect_fba_in(engine)
            if stat is not None:
                stats.append(stat)
            errors.extend(window_errors)
            continue
        t0 = time.time()
        try:
            with engine.begin() as conn:
                
                conn.execute(text("SET SESSION innodb_lock_wait_timeout = 120"))
                if name == "clearance":
                    
                    
                    conn.execute(text("DELETE FROM plc_milestone WHERE kind = 'clearance'"))
                res = conn.execute(text(COLLECTORS[name]))
                rows = res.rowcount or 0
            stats.append({"collector": name, "rows": rows,
                          "seconds": round(time.time() - t0, 1)})
        except Exception as exc:                                # noqa: BLE001
            errors.append({"collector": name,
                           "error": f"{type(exc).__name__}: {exc}"[:300],
                           "seconds": round(time.time() - t0, 1)})
    return {"stats": stats, "errors": errors}
