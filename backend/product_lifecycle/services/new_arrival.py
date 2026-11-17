
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text



MIN_SAMPLES = 3



STATUS_LABELS = {
    "pending": "待发货",
    "arranged": "已安排",
    "skipped": "不发",
}

_CACHE_TTL = 600
_cache: Dict[str, Any] = {"at": 0.0, "cands": None,
                          "smap_at": 0.0, "smap": None}
_lock = threading.Lock()












_PO_AGG = """
  SELECT sku,
    SUBSTRING_INDEX(GROUP_CONCAT(principal_name ORDER BY create_time DESC
                    SEPARATOR '||'), '||', 1) AS principal,
    SUBSTRING_INDEX(GROUP_CONCAT(COALESCE(NULLIF(item_ware_house_name,''), ware_house_name)
                    ORDER BY create_time DESC SEPARATOR '||'), '||', 1) AS warehouse,
    SUM(quantity_entry) AS entry_qty,
    MAX(update_time) AS last_po_at
  FROM caigoudan
  WHERE sku IS NOT NULL AND TRIM(sku) <> '' AND principal_name <> ''
  GROUP BY sku
"""


_STOCK_AGG = """
  SELECT sku, SUM(product_valid_num) AS valid_qty, SUM(product_onway) AS onway_qty
  FROM cangku WHERE sku IS NOT NULL AND TRIM(sku) <> ''
  GROUP BY sku
"""



_CANDIDATES_SQL = f"""
SELECT t.sku, t.product_name, t.developer, t.supplier_name, t.main_image_url,
       t.po_arrived_at, t.opened_at, t.copy_done_at, t.artwork_done_at,
       DATEDIFF(CURDATE(), t.po_arrived_at) AS stuck_days,
       g.principal, g.warehouse, g.entry_qty,
       COALESCE(k.valid_qty, 0) AS stock_qty,
       COALESCE(k.onway_qty, 0) AS onway_qty
FROM plc_timeline t
LEFT JOIN ({_PO_AGG}) g ON g.sku = t.sku COLLATE utf8mb4_0900_ai_ci
LEFT JOIN ({_STOCK_AGG}) k ON k.sku = t.sku COLLATE utf8mb4_0900_ai_ci
WHERE t.po_arrived_at IS NOT NULL
  AND t.shipped_at IS NULL
  AND t.fba_in_at IS NULL
  AND t.listed_at IS NULL
  AND t.first_order_at IS NULL
ORDER BY t.po_arrived_at DESC
"""




_SHOP_MAP_SQL = """
SELECT t.developer AS dev, y.prin AS prin, x.st AS shop, COUNT(*) AS n
FROM plc_timeline t
JOIN (SELECT sku_code AS sku,
        SUBSTRING_INDEX(GROUP_CONCAT(delivery_store ORDER BY delivery_date
                        SEPARATOR '||'), '||', 1) AS st
      FROM sku_details WHERE delivery_store <> '' AND sku_code IS NOT NULL
      GROUP BY sku_code) x
  ON x.sku = t.sku COLLATE utf8mb4_0900_ai_ci
JOIN (SELECT sku,
        SUBSTRING_INDEX(GROUP_CONCAT(principal_name ORDER BY create_time
                        SEPARATOR '||'), '||', 1) AS prin
      FROM caigoudan WHERE principal_name <> '' AND sku IS NOT NULL
      GROUP BY sku) y
  ON y.sku = t.sku COLLATE utf8mb4_0900_ai_ci
GROUP BY t.developer, y.prin, x.st
"""



def build_shop_map(rows: List[Dict[str, Any]]) -> Dict[str, Dict[Tuple[str, ...], Any]]:
    """把历史票数摊成三张查找表:(开发人,运营) / 运营 / 开发人。

    分开存而不是一张表带回退,是为了让「依据」能如实说出口 ——
    页面上要显示「按 开发人+运营 判的」还是「只按 运营 判的」,
    这两句话的可信度差一截,不能混成一句「系统建议」。
    """
    pair: Dict[Tuple[str, str], Dict[str, int]] = {}
    by_prin: Dict[str, Dict[str, int]] = {}
    by_dev: Dict[str, Dict[str, int]] = {}
    for r in rows:
        dev = (r.get("dev") or "").strip()
        prin = (r.get("prin") or "").strip()
        shop = (r.get("shop") or "").strip()
        n = int(r.get("n") or 0)
        if not shop or n <= 0:
            continue
        if dev and prin:
            pair.setdefault((dev, prin), {})[shop] = pair.get((dev, prin), {}).get(shop, 0) + n
        if prin:
            by_prin.setdefault(prin, {})[shop] = by_prin.get(prin, {}).get(shop, 0) + n
        if dev:
            by_dev.setdefault(dev, {})[shop] = by_dev.get(dev, {}).get(shop, 0) + n
    return {"pair": pair, "prin": by_prin, "dev": by_dev}


LEVEL_LABELS = {"high": "把握大", "mid": "参考", "low": "拿不准"}


def _level(share: float) -> str:
    if share >= 0.7:
        return "high"
    return "mid" if share >= 0.5 else "low"


def _top(counts: Dict[str, int], k: int = 2) -> List[Dict[str, Any]]:
    total = sum(counts.values()) or 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    return [{"shop": s, "hit": n, "total": total, "share": round(n / total, 3)}
            for s, n in ranked]


def suggest(smap: Dict[str, Any], developer: str, principal: str) -> Optional[Dict[str, Any]]:
    """给一个 (开发人, 运营) 出发货店铺建议。查不到就返回 None —— **不编**。

    回退顺序:开发人+运营 → 运营 → 开发人。每一档都要够 MIN_SAMPLES 票。
    返回里带着 basis / hit / total,页面照原样显示,别只显示一个店名就完事。
    """
    dev = (developer or "").strip()
    prin = (principal or "").strip()
    for key, basis, label in (
        ((dev, prin), "pair", "开发人+运营"),
        (prin, "prin", "运营"),
        (dev, "dev", "开发人"),
    ):
        if not key or (isinstance(key, tuple) and not all(key)):
            continue
        counts = smap[basis].get(key)
        if not counts or sum(counts.values()) < MIN_SAMPLES:
            continue
        cands = _top(counts)
        best = cands[0]
        return {
            "shop": best["shop"],
            "basis": basis,
            "basisLabel": label,
            "hit": best["hit"],
            "total": best["total"],
            "share": best["share"],
            
            
            
            "level": _level(best["share"]),
            "levelLabel": LEVEL_LABELS[_level(best["share"])],
            
            
            "alternatives": cands[1:],
        }
    return None



def _candidates(engine) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    with _lock:
        if _cache["cands"] is not None and (time.time() - _cache["at"]) < _CACHE_TTL:
            return _cache["cands"]
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(_CANDIDATES_SQL)).mappings()]
    with _lock:
        _cache.update({"at": time.time(), "cands": rows})
    return rows


def _shop_map(engine) -> Dict[str, Any]:
    with _lock:
        if _cache["smap"] is not None and (time.time() - _cache["smap_at"]) < _CACHE_TTL:
            return _cache["smap"]
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(_SHOP_MAP_SQL)).mappings()]
    smap = build_shop_map(rows)
    with _lock:
        _cache.update({"smap_at": time.time(), "smap": smap})
    return smap


def _data(engine, force: bool = False):
    if force:
        invalidate()
    return _candidates(engine), _shop_map(engine)


def _dt(v: Any) -> Optional[str]:
    return v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else (str(v) if v else None)


def _bucket(days: Optional[int]) -> str:
    if days is None:
        return "unknown"
    if days <= 14:
        return "d14"
    if days <= 30:
        return "d30"
    if days <= 60:
        return "d60"
    if days <= 120:
        return "d120"
    return "d120plus"


BUCKET_LABELS = {"d14": "0-14 天", "d30": "15-30 天", "d60": "31-60 天",
                 "d120": "61-120 天", "d120plus": "120 天以上", "unknown": "不详"}







_OTHER_CHANNEL_HINTS = ("shein", "temu", "emag")


def _warehouse_note(name: str) -> str:
    low = (name or "").lower()
    for k in _OTHER_CHANNEL_HINTS:
        if k in low:
            return "货在「%s」,不是亚马逊备货仓,店铺建议未必适用" % name
    return ""


def _shape(row: Dict[str, Any], smap: Dict[str, Any],
           plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    dev = (row.get("developer") or "").strip()
    prin = (row.get("principal") or "").strip()
    stock = int(row.get("stock_qty") or 0)
    days = row.get("stuck_days")
    days = int(days) if days is not None else None
    sug = suggest(smap, dev, prin)
    plan = plan or {}
    status = plan.get("status") or "pending"
    return {
        "sku": row["sku"],
        "productName": row.get("product_name") or "",
        "developer": dev,
        
        "operator": prin,
        "supplierName": row.get("supplier_name") or "",
        "mainImage": row.get("main_image_url") or "",
        "warehouse": row.get("warehouse") or "",
        "warehouseNote": _warehouse_note(row.get("warehouse") or ""),
        "arrivedAt": _dt(row.get("po_arrived_at")),
        "stuckDays": days,
        "bucket": _bucket(days),
        "entryQty": int(row.get("entry_qty") or 0),
        "stockQty": stock,
        "onwayQty": int(row.get("onway_qty") or 0),
        "hasStock": stock > 0,
        "suggestion": sug,
        
        "plan": {
            "status": status,
            "statusLabel": STATUS_LABELS.get(status, status),
            "targetShop": plan.get("target_shop") or "",
            "note": plan.get("note") or "",
            "decidedBy": plan.get("decided_by_name") or "",
            "decidedAt": _dt(plan.get("decided_at")),
            
            "suggestedShop": plan.get("suggested_shop") or "",
        } if plan else {"status": "pending", "statusLabel": STATUS_LABELS["pending"],
                        "targetShop": "", "note": "", "decidedBy": "",
                        "decidedAt": None, "suggestedShop": ""},
    }



def candidate_skus(engine, *, only_with_stock: bool = True) -> set:
    """光要 SKU 集合 —— 给产品列表打「需发货」小标用,不做建议、不查计划。

    ★ 默认**只要有库存的**那批。小标的含义是「这个品现在该安排发货」,
      货都不在手上的品挂个「需发货」只会让人白跑一趟仓库。
      要看全量(含没库存的)传 only_with_stock=False。
    """
    
    
    return {r["sku"] for r in _candidates(engine)
            if (not only_with_stock) or int(r.get("stock_qty") or 0) > 0}


def summary(engine, plans: Dict[str, Dict[str, Any]] = None) -> Dict[str, Any]:
    """筛选条那颗按钮要的数:能发的多少、没货的多少、按滞留分档多少。

    ★ 「能发」= 有库存 且 没被人标成「不发」。默认口径就是这个,
      两个条件都写在返回里(hasStock / skipped),页面不用自己再推一遍。
    """
    cands = _candidates(engine)          
    plans = plans or {}
    with_stock = no_stock = skipped = arranged = 0
    buckets: Dict[str, int] = {}
    for r in cands:
        st = (plans.get(r["sku"], {}) or {}).get("status") or "pending"
        if st == "skipped":
            skipped += 1
            continue
        if st == "arranged":
            arranged += 1
        if int(r.get("stock_qty") or 0) > 0:
            with_stock += 1
            b = _bucket(int(r["stuck_days"]) if r.get("stuck_days") is not None else None)
            buckets[b] = buckets.get(b, 0) + 1
        else:
            no_stock += 1
    return {
        
        "actionable": with_stock,
        "noStock": no_stock,
        "skipped": skipped,
        "arranged": arranged,
        "total": len(cands),
        "buckets": [{"key": k, "label": BUCKET_LABELS[k], "count": buckets.get(k, 0)}
                    for k in ("d14", "d30", "d60", "d120", "d120plus")],
    }


def list_new_arrivals(engine, *, plans: Dict[str, Dict[str, Any]] = None,
                      scope: str = "actionable", developer: str = "",
                      operator: str = "", bucket: str = "", search: str = "",
                      page: int = 1, page_size: int = 40) -> Dict[str, Any]:
    """待发货清单。scope: actionable(有货) / nostock(没货) / skipped(标了不发) / all。"""
    cands, smap = _data(engine)
    plans = plans or {}
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 40)))

    items = [_shape(r, smap, plans.get(r["sku"])) for r in cands]

    if scope == "actionable":
        items = [x for x in items if x["hasStock"] and x["plan"]["status"] != "skipped"]
    elif scope == "nostock":
        items = [x for x in items if not x["hasStock"] and x["plan"]["status"] != "skipped"]
    elif scope == "skipped":
        items = [x for x in items if x["plan"]["status"] == "skipped"]
    

    if developer.strip():
        items = [x for x in items if x["developer"] == developer.strip()]
    if operator.strip():
        items = [x for x in items if x["operator"] == operator.strip()]
    if bucket.strip():
        items = [x for x in items if x["bucket"] == bucket.strip()]
    if search.strip():
        kw = search.strip().lower()
        items = [x for x in items if kw in (
            x["sku"] + " " + x["productName"] + " " + x["supplierName"]).lower()]

    
    items.sort(key=lambda x: (-(x["stuckDays"] or 0), -x["stockQty"]))

    total = len(items)
    off = (page - 1) * page_size
    return {
        "total": total, "page": page, "pageSize": page_size,
        "totalPages": max(1, (total + page_size - 1) // page_size),
        "items": items[off:off + page_size],
        
        
        "developers": _facet(items, "developer"),
        "operators": _facet(items, "operator"),
    }


def _facet(items: List[Dict[str, Any]], field: str) -> List[Dict[str, Any]]:
    c: Dict[str, int] = {}
    for x in items:
        k = x.get(field) or ""
        if k:
            c[k] = c.get(k, 0) + 1
    return [{"name": k, "count": v}
            for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]


def detail_for(engine, sku: str, plan: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """单个 SKU 的发货安排信息。不在候选集里就返回 None(它不需要发货)。"""
    cands, smap = _data(engine)
    row = next((r for r in cands if r["sku"] == sku), None)
    if not row:
        return None
    return _shape(row, smap, plan)






_SHOPS_SQL = """
SELECT delivery_store AS shop, COUNT(*) AS n, MAX(delivery_date) AS last_at
FROM sku_details
WHERE delivery_store IS NOT NULL AND TRIM(delivery_store) <> ''
GROUP BY delivery_store
ORDER BY MAX(delivery_date) DESC, COUNT(*) DESC
"""


def ship_shops(engine) -> List[Dict[str, Any]]:
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(_SHOPS_SQL)).mappings()]
    return [{"shop": r["shop"], "count": int(r["n"] or 0), "lastAt": _dt(r.get("last_at"))}
            for r in rows]


def invalidate() -> None:
    """丢缓存。跑批之后调它,别让页面等满 10 分钟才看到新到货的品。"""
    with _lock:
        _cache.update({"at": 0.0, "cands": None, "smap_at": 0.0, "smap": None})
