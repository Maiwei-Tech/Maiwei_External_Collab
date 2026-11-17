
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import time
from typing import Any, Dict

from sqlalchemy import text


STAGE_ORDER = [
    
    
    ("clearance_at",    "clearance",   "清仓"),
    ("restock_at",      "restocking",  "补货中"),
    ("first_order_at",  "sold",        "已出单"),
    ("ad_on_at",        "advertising", "已开广告"),
    ("fba_in_at",       "in_stock",    "FBA在库"),
    ("shipped_at",      "in_transit",  "头程在途"),
    ("listed_at",       "listed",      "已上架"),
    ("artwork_done_at", "artwork",     "图已出"),
    ("copy_done_at",    "copy",        "文案已出"),
    ("po_arrived_at",   "arrived",     "采购到货"),
    ("po_created_at",   "purchasing",  "采购中"),
    ("opened_at",       "opened",      "已开品"),
]
STAGE_LABELS = {code: label for _f, code, label in STAGE_ORDER}


def _stage_case() -> str:
    """CASE ... 从后往前找第一个有值的锚点。"""
    whens = "\n            ".join(
        f"WHEN m.{f} IS NOT NULL THEN '{code}'" for f, code, _l in STAGE_ORDER)
    return f"CASE\n            {whens}\n            ELSE 'opened' END"


def _stage_since_case() -> str:
    whens = "\n            ".join(
        f"WHEN m.{f} IS NOT NULL THEN m.{f}" for f, code, _l in STAGE_ORDER)
    return f"CASE\n            {whens}\n            ELSE NULL END"






_SQL = f"""
INSERT INTO plc_timeline (
  sku, product_name, developer, supplier_name, main_image_url,
  opened_at, po_created_at, po_arrived_at, copy_done_at, artwork_done_at,
  listed_at, shipped_at, fba_in_at, ad_on_at, first_order_at,
  restock_at, clearance_at, restock_rounds,
  conf_json,
  days_open_to_po, days_po_to_arrive, days_arrive_to_ship,
  days_ship_to_fba, days_fba_to_ad, days_fba_to_first, days_open_to_first,
  days_first_to_restock,
  stage, stage_since, milestone_count, computed_at)
SELECT
  m.sku,
  LEFT(COALESCE(NULLIF(lm.product_name,''), NULLIF(p.product_name,''), ''), 255),
  -- ★ 开发人字段里混进过 Excel 图片公式(`=DISPIMG("ID_…")`,影刀导表漏的)。
  --   只有 4 行,但 '=' 的字典序小于中文,按开发人排时它们**恒在第一页最前面**,
  --   谁打开都先看到这坨。以 '=' 开头的一律当没填,让它落到「未记录」那组。
  LEFT(COALESCE(
    CASE WHEN lm.developer LIKE '=%' THEN NULL ELSE NULLIF(lm.developer,'') END,
    CASE WHEN p.product_developer LIKE '=%' THEN NULL ELSE NULLIF(p.product_developer,'') END,
    ''), 64),
  LEFT(COALESCE(NULLIF(lm.supplier_name,''), NULLIF(p.supplier_name,''), ''), 160),
  LEFT(COALESCE(NULLIF(p.pic_url,''), NULLIF(lm.main_image_url,''), ''), 512),
  m.opened_at, m.po_created_at, m.po_arrived_at, m.copy_done_at, m.artwork_done_at,
  m.listed_at, m.shipped_at, m.fba_in_at, m.ad_on_at, m.first_order_at,
  m.restock_at, m.clearance_at, m.restock_rounds,
  m.conf_json,
  -- opened 也可能是数据边界(产品在建库前就在卖了),这时它不是真实开品日
  IF(COALESCE(m.opened_cf,1) = 4, NULL, DATEDIFF(m.po_created_at, m.opened_at)),
  DATEDIFF(m.po_arrived_at,  m.po_created_at),
  -- ★ 只要这段两头有任何一个是「数据边界」(confidence=4),就不算天数。
  --   边界锚点是「数据从这天开始有」,不是「这天发生了这件事」——
  --   拿它算出来的是负数或假的短周期,会把中位数带偏。宁可 NULL。
  IF(COALESCE(m.shipped_cf,1) = 4, NULL, DATEDIFF(m.shipped_at, m.po_arrived_at)),
  IF(COALESCE(m.shipped_cf,1) = 4 OR COALESCE(m.fba_cf,1) = 4, NULL,
     DATEDIFF(m.fba_in_at, m.shipped_at)),
  IF(COALESCE(m.fba_cf,1) = 4 OR COALESCE(m.ad_cf,1) = 4, NULL,
     DATEDIFF(m.ad_on_at, m.fba_in_at)),
  IF(COALESCE(m.fba_cf,1) = 4, NULL, DATEDIFF(m.first_order_at, m.fba_in_at)),
  IF(COALESCE(m.opened_cf,1) = 4, NULL, DATEDIFF(m.first_order_at, m.opened_at)),
  -- 首单→首次补货。★ 只有这一段有时长:补货按定义就发生在首单之后(采集器
  --   的 WHERE 就是这么写的),所以它恒为正,拿去做中位数是有意义的。
  --   **清仓不设时长列** —— 87% 的清仓品是首单前进池的,算出来全是负数。
  DATEDIFF(m.restock_at, m.first_order_at),
  {_stage_case()},
  {_stage_since_case()},
  m.n,
  NOW()
FROM (
  SELECT sku,
    MAX(CASE WHEN kind='opened'       THEN occurred_at END) AS opened_at,
    MAX(CASE WHEN kind='po_created'   THEN occurred_at END) AS po_created_at,
    MAX(CASE WHEN kind='po_arrived'   THEN occurred_at END) AS po_arrived_at,
    MAX(CASE WHEN kind='copy_done'    THEN occurred_at END) AS copy_done_at,
    MAX(CASE WHEN kind='artwork_done' THEN occurred_at END) AS artwork_done_at,
    MAX(CASE WHEN kind='listed'       THEN occurred_at END) AS listed_at,
    MAX(CASE WHEN kind='shipped'      THEN occurred_at END) AS shipped_at,
    MAX(CASE WHEN kind='fba_in'       THEN occurred_at END) AS fba_in_at,
    MAX(CASE WHEN kind='ad_on'        THEN occurred_at END) AS ad_on_at,
    MAX(CASE WHEN kind='first_order'  THEN occurred_at END) AS first_order_at,
    MAX(CASE WHEN kind='restock'      THEN occurred_at END) AS restock_at,
    MAX(CASE WHEN kind='clearance'    THEN occurred_at END) AS clearance_at,
    -- 补货轮次存在 payload 里(plc_milestone 一个 (sku,kind) 只有一行,
    -- 装不下「发生了 N 次」这件事)。取不到就是 NULL,不填 0 —— 同本文件的既定口径。
    MAX(CASE WHEN kind='restock'
        THEN CAST(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.rounds')) AS UNSIGNED) END)
        AS restock_rounds,
    MAX(CASE WHEN kind='opened'  THEN confidence END) AS opened_cf,
    MAX(CASE WHEN kind='shipped' THEN confidence END) AS shipped_cf,
    MAX(CASE WHEN kind='fba_in'  THEN confidence END) AS fba_cf,
    MAX(CASE WHEN kind='ad_on'   THEN confidence END) AS ad_cf,
    JSON_OBJECTAGG(kind, confidence) AS conf_json,
    COUNT(*) AS n
  FROM plc_milestone
  GROUP BY sku
) m
LEFT JOIN productList p            ON p.sku  = m.sku COLLATE utf8mb4_0900_ai_ci
LEFT JOIN listing_product_master lm ON lm.sku = m.sku COLLATE utf8mb4_0900_ai_ci
ON DUPLICATE KEY UPDATE
  product_name=VALUES(product_name), developer=VALUES(developer),
  supplier_name=VALUES(supplier_name), main_image_url=VALUES(main_image_url),
  opened_at=VALUES(opened_at), po_created_at=VALUES(po_created_at),
  po_arrived_at=VALUES(po_arrived_at), copy_done_at=VALUES(copy_done_at),
  artwork_done_at=VALUES(artwork_done_at), listed_at=VALUES(listed_at),
  shipped_at=VALUES(shipped_at), fba_in_at=VALUES(fba_in_at),
  ad_on_at=VALUES(ad_on_at), first_order_at=VALUES(first_order_at),
  restock_at=VALUES(restock_at), clearance_at=VALUES(clearance_at),
  restock_rounds=VALUES(restock_rounds),
  conf_json=VALUES(conf_json),
  days_open_to_po=VALUES(days_open_to_po), days_po_to_arrive=VALUES(days_po_to_arrive),
  days_arrive_to_ship=VALUES(days_arrive_to_ship), days_ship_to_fba=VALUES(days_ship_to_fba),
  days_fba_to_ad=VALUES(days_fba_to_ad), days_fba_to_first=VALUES(days_fba_to_first),
  days_open_to_first=VALUES(days_open_to_first),
  days_first_to_restock=VALUES(days_first_to_restock),
  stage=VALUES(stage), stage_since=VALUES(stage_since),
  milestone_count=VALUES(milestone_count), computed_at=VALUES(computed_at)
"""


def materialize(engine) -> Dict[str, Any]:
    t0 = time.time()
    with engine.begin() as conn:
        conn.execute(text("SET SESSION innodb_lock_wait_timeout = 120"))
        res = conn.execute(text(_SQL))
    return {"rows": res.rowcount or 0, "seconds": round(time.time() - t0, 1)}


def summary(engine) -> Dict[str, Any]:
    """跑完看一眼:各阶段多少 SKU、各锚点覆盖多少。出问题一眼能看出来。"""
    with engine.connect() as conn:
        stages = [dict(r) for r in conn.execute(text(
            "SELECT stage, COUNT(*) n FROM plc_timeline GROUP BY stage ORDER BY n DESC"
        )).mappings()]
        cov = dict(conn.execute(text("""
            SELECT COUNT(*) total,
              SUM(opened_at IS NOT NULL)       opened,
              SUM(po_created_at IS NOT NULL)   po_created,
              SUM(po_arrived_at IS NOT NULL)   po_arrived,
              SUM(copy_done_at IS NOT NULL)    copy_done,
              SUM(artwork_done_at IS NOT NULL) artwork_done,
              SUM(listed_at IS NOT NULL)       listed,
              SUM(shipped_at IS NOT NULL)      shipped,
              SUM(fba_in_at IS NOT NULL)       fba_in,
              SUM(ad_on_at IS NOT NULL)        ad_on,
              SUM(first_order_at IS NOT NULL)  first_order
            FROM plc_timeline""")).mappings().first() or {})
        
        bad = conn.execute(text("""
            SELECT COUNT(*) FROM plc_timeline
            WHERE days_open_to_po < 0 OR days_po_to_arrive < 0 OR days_arrive_to_ship < 0
               OR days_ship_to_fba < 0 OR days_fba_to_first < 0""")).scalar()
    return {"stages": stages, "coverage": {k: int(v or 0) for k, v in cov.items()},
            "negative_durations": int(bad or 0)}
