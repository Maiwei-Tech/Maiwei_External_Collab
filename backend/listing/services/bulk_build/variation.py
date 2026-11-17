
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple


PARENT_FORBIDDEN = ("purchasable_offer", "list_price", "fulfillment_availability")




PARENT_KEEP = {
    "item_name", "brand", "manufacturer", "product_description", "bullet_point",
    "generic_keyword", "condition_type", "country_of_origin",
    "recommended_browse_nodes", "main_product_image_locator",
    "supplier_declared_has_product_identifier_exemption",
    "externally_assigned_product_identifier", "merchant_suggested_asin",
    "parentage_level", "variation_theme", "child_parent_sku_relationship",
}


COMMON_THEMES = ("COLOR", "SIZE", "COLOR_SIZE", "THEME", "COLLECTION_NAME", "STYLE_NAME")


def normalize_theme_input(raw: str) -> List[List[str]]:
    """See the collaboration README for environment and data scope."""
    s = str(raw or "").strip().upper().replace("+", "/").replace(" ", "_")
    s = re.sub(r"_+", "_", s).strip("_/")
    if not s:
        return []
    by_slash = [p for p in s.split("/") if p]
    cands = [by_slash]
    if any("_" in p for p in by_slash):
        cands.append([q for p in by_slash for q in p.split("_") if q])
    return cands


def atoms(theme_value: str) -> List[str]:
    """把 variation_theme 枚举值拆成维度原子。**只按 `/` 拆**。"""
    return [p.strip().upper() for p in str(theme_value or "").split("/") if p.strip()]


def dimension_attrs(theme_value: str) -> List[str]:
    """维度原子 → Amazon 属性名(小写),只该出现在子体上。"""
    return [a.lower() for a in atoms(theme_value)]


def _enum_of(node: Any) -> List[str]:
    if not isinstance(node, dict):
        return []
    if node.get("enum"):
        return [str(x) for x in node["enum"]]
    for k in ("anyOf", "oneOf"):
        for s in (node.get(k) or []):
            if isinstance(s, dict) and s.get("enum"):
                return [str(x) for x in s["enum"]]
    return []


def theme_enum_value(props: Dict[str, Any], excel_theme: str) -> str:
    """See the collaboration README for environment and data scope."""
    sub = (((props.get("variation_theme") or {}).get("items") or {}).get("properties") or {})
    enum = _enum_of(sub.get("name") or {})
    for want in normalize_theme_input(excel_theme):
        want_set = set(want)
        for v in enum:
            if set(atoms(v)) == want_set:
                return v
    return ""


def theme_suggestions(props: Dict[str, Any], limit: int = 12) -> List[str]:
    """这个类目到底支持哪些维度 —— 报错时一并告诉运营,别让人猜。"""
    sub = (((props.get("variation_theme") or {}).get("items") or {}).get("properties") or {})
    return _enum_of(sub.get("name") or {})[:limit]


def _typed(value: str, mk: str, lang: str, props: Dict[str, Any], attr: str) -> List[Dict[str, Any]]:
    """按 schema 决定要不要带 language_tag —— 它是 value 的**兄弟**属性。"""
    sub = (((props.get(attr) or {}).get("items") or {}).get("properties") or {})
    item: Dict[str, Any] = {"value": value, "marketplace_id": mk}
    if "language_tag" in sub:
        item["language_tag"] = lang
    return [item]


def parent_sku(group_key: str, members: List[Dict[str, Any]]) -> str:
    """See the collaboration README for environment and data scope."""
    for m in members:
        recorded = str(m.get("parent_msku") or "").strip()
        if recorded:
            return recorded

    seeds = sorted(str(m.get("source_sku") or "").strip()
                   for m in members if str(m.get("source_sku") or "").strip())
    seed = seeds[0] if seeds else ""

    mskus = [str(m.get("msku") or "").strip() for m in members if m.get("msku")]
    if mskus:
        pre = mskus[0]
        for s in mskus[1:]:
            i = 0
            while i < min(len(pre), len(s)) and pre[i] == s[i]:
                i += 1
            pre = pre[:i]
        pre = pre.rstrip("-_ ")
        if len(pre) >= 4:
            
            
            
            
            
            
            
            
            
            
            cand = f"{pre}-{seed}-P" if seed else f"{pre}-P"
            
            return cand if len(cand) <= 40 else (f"{seed}-P" if seed else f"{pre}-P")

    if seed:
        return f"VP-{group_key}-{seed}"
    return f"VP-{group_key}"


def make_parent_body(child_body: Dict[str, Any], *, theme_value: str, mk: str,
                     lang: str, props: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """拿一个子体的 payload 造父体:剥掉报价/库存/维度值,打上 parent 角色。"""
    body = copy.deepcopy(child_body)
    attrs = body.get("attributes") or {}
    stripped: List[str] = []
    for key in list(PARENT_FORBIDDEN) + dimension_attrs(theme_value):
        if key in attrs:
            attrs.pop(key, None)
            stripped.append(key)
    attrs["parentage_level"] = [{"value": "parent", "marketplace_id": mk}]
    attrs["variation_theme"] = [{"name": theme_value, "marketplace_id": mk}]
    attrs.pop("child_parent_sku_relationship", None)
    body["attributes"] = attrs
    return body, stripped


def shrink_parent(pbody: Dict[str, Any], issues: List[Dict[str, Any]],
                  props: Dict[str, Any], required_top: List[str]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    attrs = pbody.get("attributes") or {}
    keep = set(PARENT_KEEP) | set(required_top or [])
    dropped: List[str] = []
    for it in (issues or []):
        if str(it.get("severity", "")).upper() != "ERROR":
            continue
        for name in (it.get("attributeNames") or []):
            n = str(name or "").strip()
            if not n or n in keep or n not in attrs:
                continue
            attrs.pop(n, None)
            dropped.append(n)
    return dropped


def apply_child_role(body: Dict[str, Any], *, parent: str, theme_value: str,
                     dim_value: str, mk: str, lang: str,
                     props: Dict[str, Any]) -> List[str]:
    """给子体打上 child 角色 + 指向父体 + 填本行的维度值。返回填了哪些维度属性。"""
    attrs = body.setdefault("attributes", {})
    attrs["parentage_level"] = [{"value": "child", "marketplace_id": mk}]
    attrs["variation_theme"] = [{"name": theme_value, "marketplace_id": mk}]
    attrs["child_parent_sku_relationship"] = [{
        "child_relationship_type": "variation",
        "parent_sku": parent,
        "marketplace_id": mk,
    }]
    filled = []
    dims = dimension_attrs(theme_value)
    
    parts = [p.strip() for p in str(dim_value or "").replace("|", "/").split("/")] \
        if len(dims) > 1 else [str(dim_value or "").strip()]
    for attr, val in zip(dims, parts):
        if not val:
            continue
        attrs[attr] = _typed(val, mk, lang, props, attr)
        filled.append(f"{attr}={val}")
    return filled


def group_rows(rows: List[Dict[str, Any]]) -> Dict[Tuple[Any, str], List[Dict[str, Any]]]:
    """按 (店铺, 变体族) 分组。校验阶段已保证同族同店、同维度、值不重复、至少 2 行。"""
    out: Dict[Tuple[Any, str], List[Dict[str, Any]]] = {}
    for r in rows:
        g = str(r.get("variation_group") or "").strip()
        if not g:
            continue
        out.setdefault((r.get("shop_id"), g), []).append(r)
    return out
