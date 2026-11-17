
"""按店学「先例值」—— 品牌、产地、GTIN 豁免这些不该让运营填,也不该硬编码。

每家店的品牌、目标人群、安全声明都不一样(DEMO-2E96-UK 是 Jdbefuy、DEMO-228D-UK 是 lunictto),
写死在代码里就是下一个店接不上。这里从该店**已成功提交**的 payload 里统计:
同一个属性,取多数派的值;覆盖率不够就不给,让 auto_repair 去处理。

★ 只学「与商品无关的店铺级常量」。商品相关的(颜色/尺寸/材质/件数)一律不学 ——
  那些必须一品一值,学出来就是把 A 商品的材质安到 B 商品头上。
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any, Dict, List

from sqlalchemy import text


SHOP_LEVEL_ATTRS = {
    "brand", "manufacturer", "country_of_origin", "condition_type",
    "supplier_declared_dg_hz_regulation", "supplier_declared_has_product_identifier_exemption",
    "batteries_required", "batteries_included",
    "eu_toys_safety_directive_warning", "eu_toys_safety_directive_age_warning",
    "eu_toys_safety_directive_language",
    "lifestyle",
}












BANNED_BRANDS = {"generic", "unbranded", "no brand", "generic brand", "oem"}


NEVER_LEARN = {
    "warranty_description",
    "item_name", "bullet_point", "product_description", "generic_keyword",
    "color", "size", "style", "material", "fabric_type", "outer", "weave_type",
    "number_of_items", "unit_count", "item_dimensions", "item_package_dimensions",
    "item_package_weight", "model_name", "model_number", "part_number",
    "purchasable_offer", "list_price", "fulfillment_availability",
    "main_product_image_locator", "merchant_suggested_asin",
    "externally_assigned_product_identifier", "included_components",
    "parentage_level", "child_parent_sku_relationship", "variation_theme",
    "care_instructions", "age_range_description", "target_audience_keyword",
    "department", "target_gender", "safety_warning",
    "manufacturer_minimum_age", "manufacturer_maximum_age",
}

MIN_SAMPLES = 5
MIN_SHARE = 0.7








GLOBAL_LEVEL_ATTRS = {
    "country_of_origin", "condition_type",
    "supplier_declared_dg_hz_regulation",
    "supplier_declared_has_product_identifier_exemption",
    "batteries_required", "batteries_included",
}
GLOBAL_MIN_SAMPLES = 30
GLOBAL_MIN_SHARE = 0.9          


def _strip_mk(v: Any) -> Any:
    """把 marketplace_id 摘掉 —— 跨站点统计时它会把同一个值拆成不同字符串。"""
    if isinstance(v, list):
        return [_strip_mk(x) for x in v]
    if isinstance(v, dict):
        return {k: _strip_mk(x) for k, x in v.items() if k != "marketplace_id"}
    return v


def _majority(rows: List[Dict[str, Any]], allow: set, min_share: float,
              *, cross_marketplace: bool = False) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    norm = _strip_mk if cross_marketplace else (lambda x: x)
    agg: Dict[str, Counter] = defaultdict(Counter)
    for attrs in rows:
        for k, v in attrs.items():
            if k in NEVER_LEARN or k not in allow:
                continue
            if k.startswith("other_product_image"):
                continue
            try:
                agg[k][json.dumps(norm(v), ensure_ascii=False, sort_keys=True)] += 1
            except Exception:
                continue
    n = len(rows)
    out: Dict[str, Any] = {}
    for k, c in agg.items():
        top, hit = c.most_common(1)[0]
        if hit / n >= min_share:
            try:
                out[k] = json.loads(top)
            except Exception:
                continue
    return out


def _inject_mk(v: Any, marketplace_id: str) -> Any:
    """跨站点学来的值要把本站的 marketplace_id 补回去。"""
    if not marketplace_id:
        return v
    if isinstance(v, list):
        return [_inject_mk(x, marketplace_id) for x in v]
    if isinstance(v, dict) and "value" in v:
        return {**v, "marketplace_id": marketplace_id}
    return v


def _brand_value_of(v: Any) -> str:
    """从 SP-API 那套 [{value: "X", ...}] 里取出品牌字符串,小写去空格。
    取不到就返回 ''(空串不在 BANNED_BRANDS 里,不会误伤)。"""
    if isinstance(v, list) and v and isinstance(v[0], dict):
        v = v[0].get("value")
    return str(v or "").strip().lower()


def is_banned_brand(v: Any) -> bool:
    """给外部(builder)共用同一份判据 —— 两处各写一套迟早会分叉。"""
    return _brand_value_of(v) in BANNED_BRANDS


def learn(engine, shop_name: str, product_type: str = "",
          marketplace_id: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    rows = _load_payloads(engine, shop_name, product_type)
    if len(rows) < MIN_SAMPLES and product_type:
        rows = _load_payloads(engine, shop_name, "")
    out = _majority(rows, SHOP_LEVEL_ATTRS, MIN_SHARE) if len(rows) >= MIN_SAMPLES else {}
    
    
    
    for _k in ("brand", "manufacturer"):
        if _brand_value_of(out.get(_k)) in BANNED_BRANDS:
            out.pop(_k, None)

    missing = GLOBAL_LEVEL_ATTRS - set(out)
    if missing:
        g = _load_payloads(engine, "", "", limit=400)
        if len(g) >= GLOBAL_MIN_SAMPLES:
            for k, v in _majority(g, missing, GLOBAL_MIN_SHARE,
                                  cross_marketplace=True).items():
                out.setdefault(k, _inject_mk(v, marketplace_id))
    return out


def _load_payloads(engine, shop_name: str, product_type: str,
                   limit: int = 60) -> List[Dict[str, Any]]:
    """shop_name 传空串 = 不限店铺(全公司口径,给 learn 的第三层用)。"""
    sql = """
        SELECT payload_json FROM amazon_listing_submission_events
        WHERE operation = 'SUBMIT' AND status = 'ACCEPTED'
          AND payload_json IS NOT NULL AND payload_json <> ''
    """
    p: Dict[str, Any] = {}
    if shop_name:
        sql += " AND shop_name = :s"
        p["s"] = shop_name
    if product_type:
        sql += " AND product_type = :pt"
        p["pt"] = product_type
    sql += f" ORDER BY id DESC LIMIT {int(limit)}"
    out = []
    with engine.connect() as c:
        for r in c.execute(text(sql), p).mappings():
            try:
                d = json.loads(r["payload_json"])
                a = d.get("attributes") or d
                if isinstance(a, dict) and a:
                    out.append(a)
            except Exception:
                continue
    return out
