"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from listing.services.competitor_rapidapi import (
    _detect_age_range,
    _detect_gender,
    _parse_dimensions,
    _parse_first_int,
    _parse_weight,
    extract_asin,  
)

_CATALOG_INCLUDED_DATA = (
    "summaries,attributes,classifications,salesRanks,images,"
    "relationships,dimensions,productTypes,identifiers"
)




@lru_cache(maxsize=1)
def _marketplaces_config() -> Dict[str, Dict[str, Any]]:
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config_data", "marketplaces.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def marketplace_id_for_country(country_or_code: str) -> str:
    """GB / UK / DE ... → marketplaceId;命中不到返空串。"""
    key = (country_or_code or "").strip().upper()
    if not key:
        return ""
    for mp_id, meta in _marketplaces_config().items():
        if not isinstance(meta, dict):
            continue
        if key in (str(meta.get("country") or "").upper(), str(meta.get("code") or "").upper()):
            return mp_id
    return ""


def amazon_domain_for_country(country: str) -> str:
    return {
        "GB": "co.uk", "US": "com", "DE": "de", "FR": "fr", "IT": "it",
        "ES": "es", "NL": "nl", "SE": "se", "PL": "pl", "IE": "ie",
        "AU": "com.au", "JP": "co.jp", "CA": "ca",
    }.get((country or "").upper(), "com")




def _pick_marketplace(entries: Any, marketplace_id: str) -> Dict[str, Any]:
    """目录各段(summaries/images/...)是 per-marketplace 数组;取目标那条,兜底第一条。"""
    if not isinstance(entries, list) or not entries:
        return {}
    for e in entries:
        if isinstance(e, dict) and e.get("marketplaceId") == marketplace_id:
            return e
    first = entries[0]
    return first if isinstance(first, dict) else {}


def _attr_first(attributes: Dict[str, Any], *keys: str) -> str:
    """attributes[key] 形如 [{"value": ...}];按 keys 顺序取第一个非空 value。"""
    if not isinstance(attributes, dict):
        return ""
    for k in keys:
        v = attributes.get(k)
        if isinstance(v, list) and v:
            first = v[0]
            if isinstance(first, dict):
                val = first.get("value")
                if val not in (None, ""):
                    return str(val).strip()
            elif first not in (None, ""):
                return str(first).strip()
    return ""


def _attr_values(attributes: Dict[str, Any], key: str, limit: Optional[int] = None) -> List[str]:
    out: List[str] = []
    v = attributes.get(key) if isinstance(attributes, dict) else None
    if isinstance(v, list):
        for it in v:
            if isinstance(it, dict) and it.get("value") not in (None, ""):
                out.append(str(it["value"]).strip())
            elif isinstance(it, str) and it.strip():
                out.append(it.strip())
    return out[:limit] if limit else out




def _to_cm(d: Any) -> Optional[float]:
    if not isinstance(d, dict):
        return None
    try:
        v = float(d.get("value"))
    except (TypeError, ValueError):
        return None
    unit = str(d.get("unit") or "").lower()
    if unit.startswith("millimet"):
        return round(v * 0.1, 2)
    if unit == "mm":
        return round(v * 0.1, 2)
    if unit.startswith("met") or unit == "m":
        return round(v * 100, 2)
    if unit.startswith("inch") or unit in ("in", '"'):
        return round(v * 2.54, 2)
    if unit.startswith("feet") or unit.startswith("foot"):
        return round(v * 30.48, 2)
    return round(v, 2)  


def _to_g(d: Any) -> Optional[float]:
    if not isinstance(d, dict):
        return None
    try:
        v = float(d.get("value"))
    except (TypeError, ValueError):
        return None
    unit = str(d.get("unit") or "").lower()
    if unit.startswith("kilo") or unit == "kg":
        return round(v * 1000, 1)
    if unit.startswith("pound") or unit in ("lb", "lbs"):
        return round(v * 453.592, 1)
    if unit.startswith("ounce") or unit == "oz":
        return round(v * 28.3495, 1)
    if unit.startswith("milligram") or unit == "mg":
        return round(v * 0.001, 1)
    return round(v, 1)  


def _dims_from_block(block: Any) -> Optional[Dict[str, Any]]:
    """dimensions.item / .package 形如 {height:{unit,value}, length:.., width:..} → {lengthCm,widthCm,heightCm}"""
    if not isinstance(block, dict):
        return None
    length = _to_cm(block.get("length"))
    width = _to_cm(block.get("width"))
    height = _to_cm(block.get("height"))
    if length is None and width is None and height is None:
        return None
    return {"lengthCm": length, "widthCm": width, "heightCm": height}




def normalize_catalog_competitor(item: Dict[str, Any], marketplace_id: str) -> Optional[Dict[str, Any]]:
    """SP-API catalog item → normalizeCompetitorData 同形态(前端反填零改动)。"""
    if not isinstance(item, dict):
        return None

    asin = item.get("asin") or ""
    summary = _pick_marketplace(item.get("summaries"), marketplace_id)
    attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}

    
    
    
    
    
    
    
    category_path: List[Dict[str, Any]] = []
    seen_ids = set()

    def _push_cat(cid: Any, name: Any) -> None:
        cid_s = str(cid or "").strip()
        nm = str(name or "").strip()
        if not (cid_s or nm) or cid_s in seen_ids:
            return
        if cid_s:
            seen_ids.add(cid_s)
        category_path.append({"id": cid_s, "name": nm, "nativeName": nm})

    chain: List[Tuple[str, str]] = []
    cls_block = _pick_marketplace(item.get("classifications"), marketplace_id)
    for node in (cls_block.get("classifications") or []):
        walker = node
        depth = 0
        while isinstance(walker, dict) and depth < 12:
            chain.append((
                str(walker.get("classificationId") or "").strip(),
                str(walker.get("displayName") or "").strip(),
            ))
            walker = walker.get("parent")
            depth += 1
        break  
    for cid, nm in reversed(chain):
        if nm.lower() in ("categories", "category"):
            continue
        _push_cat(cid, nm)
    browse = summary.get("browseClassification") if isinstance(summary.get("browseClassification"), dict) else {}
    if browse:
        
        _push_cat(browse.get("classificationId"), browse.get("displayName"))

    
    bsr: List[Dict[str, Any]] = []
    ranks_block = _pick_marketplace(item.get("salesRanks"), marketplace_id)
    for r in (ranks_block.get("displayGroupRanks") or []):
        if isinstance(r, dict) and r.get("rank") is not None:
            bsr.append({"rank": r.get("rank"), "category": str(r.get("title") or "").strip()})
    for r in (ranks_block.get("classificationRanks") or []):
        if isinstance(r, dict) and r.get("rank") is not None:
            bsr.append({"rank": r.get("rank"), "category": str(r.get("title") or "").strip()})

    
    
    if not category_path and bsr:
        seen_names = set()
        for r in reversed(bsr):
            nm = str(r.get("category") or "").strip()
            if nm and nm.lower() not in seen_names:
                seen_names.add(nm.lower())
                category_path.append({"id": "", "name": nm, "nativeName": nm})

    
    images: List[str] = []
    img_block = _pick_marketplace(item.get("images"), marketplace_id)
    raw_imgs = img_block.get("images") if isinstance(img_block.get("images"), list) else []
    main = [i.get("link") for i in raw_imgs if isinstance(i, dict) and i.get("variant") == "MAIN" and i.get("link")]
    rest = [i.get("link") for i in raw_imgs if isinstance(i, dict) and i.get("variant") != "MAIN" and i.get("link")]
    for link in main + rest:
        if link and link not in images:
            images.append(link)
    if not images:
        for link in _attr_values(attributes, "main_product_image_locator") + _attr_values(attributes, "other_product_image_locator_1"):
            if link and link not in images:
                images.append(link)

    
    parent_asin = ""
    rel_block = _pick_marketplace(item.get("relationships"), marketplace_id)
    for rel in (rel_block.get("relationships") or []):
        if isinstance(rel, dict) and (rel.get("type") == "VARIATION"):
            parents = rel.get("parentAsins") or []
            if parents:
                parent_asin = str(parents[0]).strip()
                break

    
    pt_block = _pick_marketplace(item.get("productTypes"), marketplace_id)
    catalog_product_type = str(pt_block.get("productType") or "").strip()

    
    dim_block = _pick_marketplace(item.get("dimensions"), marketplace_id)
    item_dims = _dims_from_block(dim_block.get("item")) if isinstance(dim_block.get("item"), dict) else None
    pkg_dims = _dims_from_block(dim_block.get("package")) if isinstance(dim_block.get("package"), dict) else None
    item_weight = None
    if isinstance(dim_block.get("item"), dict):
        wg = _to_g(dim_block["item"].get("weight"))
        if wg is not None:
            item_weight = {"grams": wg}
    if item_weight is None:
        aw = attributes.get("item_weight")
        if isinstance(aw, list) and aw and isinstance(aw[0], dict):
            wg = _to_g(aw[0])
            if wg is not None:
                item_weight = {"grams": wg}
    if item_dims is None:
        item_dims = _parse_dimensions(_attr_first(attributes, "item_dimensions", "item_display_dimensions"))

    
    bullets = _attr_values(attributes, "bullet_point", limit=5)
    description = _attr_first(attributes, "product_description")

    brand = str(summary.get("brand") or "").strip() or _attr_first(attributes, "brand")
    title = str(summary.get("itemName") or "").strip() or _attr_first(attributes, "item_name")

    suggestions = _build_suggestions(asin, brand, attributes, summary, images, item_dims, pkg_dims, item_weight)

    normalized: Dict[str, Any] = {
        "asin": asin,
        "title": title,
        "brand": brand,
        "bullets": bullets,
        "description": description,
        "keywords": "",
        
        "price": None,
        "priceText": "",
        "originalPrice": None,
        "currency": str((_marketplaces_config().get(marketplace_id) or {}).get("currency") or ""),
        "images": images,
        "videos": [],
        "starRating": None,
        "numRatings": None,
        "isBestSeller": False,
        "isAmazonChoice": False,
        "salesVolume": "",
        "productInfo": {},
        "productDetails": {},
        "categoryPath": category_path,
        "bestSellersRank": bsr,
        "parentAsin": parent_asin or None,
        "customersSay": "",
        "sourceUrl": f"https://www.amazon.{amazon_domain_for_country((_marketplaces_config().get(marketplace_id) or {}).get('country') or 'US')}/dp/{asin}" if asin else "",
        "suggestions": suggestions,
        "catalogProductType": catalog_product_type,
        "dataSource": "sp-api-catalog",
    }
    if browse:
        normalized["catalogBrowseClassification"] = {
            "classificationId": browse.get("classificationId"),
            "displayName": browse.get("displayName"),
        }
    return normalized


def _build_suggestions(
    asin: str,
    brand: str,
    attributes: Dict[str, Any],
    summary: Dict[str, Any],
    images: List[str],
    item_dims: Optional[Dict[str, Any]],
    pkg_dims: Optional[Dict[str, Any]],
    item_weight: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """把 SP-API attributes 映射到 step3 表单反填建议(键对齐 extract_competitor_suggestions)。"""
    def a(*keys: str) -> str:
        return _attr_first(attributes, *keys)

    department_raw = a("department", "target_gender", "target_audience_keyword")
    age_raw = a("age_range_description", "manufacturer_minimum_age")

    return {
        "asin": asin,
        "brand": brand,
        "manufacturer": a("manufacturer"),
        "modelName": a("model_name", "model_number", "part_number"),
        "style": a("style", "style_name"),
        "targetGender": _detect_gender(department_raw) or department_raw,
        "ageRangeDescription": _detect_age_range(age_raw) or age_raw,
        "fabricType": a("fabric_type", "material", "material_composition"),
        "productTypeName": a("item_type_name", "item_type_keyword"),
        "waterResistanceLevel": a("water_resistance_level"),
        "weaveType": a("weave_type"),
        "careInstructions": a("care_instructions", "special_care_instructions"),
        "unitCount": _parse_first_int(a("number_of_items", "unit_count")),
        "unitCountType": "Count",
        "countryOfOrigin": a("country_of_origin"),
        "outerMaterial": a("outer_material_type", "outer_material"),
        "innerMaterial": a("inner_material_type", "lining_description"),
        "closureType": a("closure_type", "closure"),
        "strapType": a("strap_type", "handle_type"),
        "handleMaterial": a("handle_material"),
        "numberOfHandles": _parse_first_int(a("number_of_handles")),
        "numberOfCompartments": _parse_first_int(a("number_of_compartments", "number_of_sections")),
        "numberOfPockets": _parse_first_int(a("number_of_pockets", "pocket_count")),
        "pocketDescription": a("pocket_description"),
        "capacity": a("capacity", "volume_capacity_name"),
        "recommendedUses": a("recommended_uses_for_product"),
        "specialFeature": a("special_feature"),
        "itemShape": a("item_shape", "shape"),
        "pattern": a("pattern", "pattern_type"),
        "color": a("color", "color_name"),
        "season": a("season"),
        "packageDimensions": pkg_dims,
        "itemDimensions": item_dims,
        "itemWeight": item_weight,
        "packageWeight": item_weight,
        "price": None,
        "currency": "",
        "images": images,
        "productInfoRaw": {},
        "productDetailsRaw": {},
    }
