"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


def _to_number(value: Any) -> Optional[float]:
    """容错的 Number 转换,跟 server.js toNumber 一致。"""
    if value is None or value == "":
        return None
    try:
        n = float(value)
        return n if n == n else None  
    except (TypeError, ValueError):
        return None


def _normalize_unit_count_type(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "count"
    lower = raw.lower()
    aliases = {
        "count": "count",
        "counts": "count",
        "each": "count",
        "unit": "count",
        "units": "count",
        "piece": "count",
        "pieces": "count",
        "pc": "count",
        "pcs": "count",
        "个": "count",
        "件": "count",
        "套": "count",
        "meter": "meters",
        "meters": "meters",
        "metre": "meters",
        "metres": "meters",
        "m": "meters",
        "米": "meters",
        "centimeter": "centimeters",
        "centimeters": "centimeters",
        "centimetre": "centimeters",
        "centimetres": "centimeters",
        "cm": "centimeters",
        "厘米": "centimeters",
        "millimeter": "millimeters",
        "millimeters": "millimeters",
        "millimetre": "millimeters",
        "millimetres": "millimeters",
        "mm": "millimeters",
        "毫米": "millimeters",
        "inch": "inches",
        "inches": "inches",
        "in": "inches",
        "英寸": "inches",
    }
    return aliases.get(lower) or aliases.get(raw) or raw


def _split_lines(text: Optional[str]) -> List[str]:
    """飞书五点 / 多行字段切行 + 去空。"""
    if not text or not isinstance(text, str):
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def _clean_description_text(value: Any, *, strip_tail: bool = False) -> str:
    """See the collaboration README for environment and data scope."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    text = re.sub(r"^\s*```(?:html)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```\s*$", "", text)
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<\s*/\s*p\s*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<\s*li[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"<\s*/\s*li\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    leading_label_re = re.compile(
        r"^\s*[^\w]*(Product\s+Description|Product\s+Features?|Produktbeschreibung|Produktmerkmale)\s*[:：\-]*\s*",
        re.I,
    )
    for _ in range(4):
        new_text = leading_label_re.sub("", text).lstrip(" \t\r\n-:：")
        if new_text == text:
            break
        text = new_text
    
    
    if strip_tail:
        _tail_m = re.search(
            r"(?is)\n*\s*(Specifications\s*(?:&|and)\s*Notes?|Package\s*(?:Includes|Contents|Include)|Important\s*Notes?)\s*[:：]?.*$",
            text,
        )
        if _tail_m and _tail_m.start() >= len(text) * 0.5:
            text = text[:_tail_m.start()].rstrip()
    return re.sub(r"[ \t]+", " ", text).replace(" \n", "\n").strip()


def _collect_images(feishu: Dict[str, Any], product: Dict[str, Any]) -> List[str]:
    """主图 + 套图 URL 列表,去重。

    优先级:fs_image_link → fs_main_images → fs_content_images → mysql_pic_url
    fs_data 里这些字段可能是 URL 字符串、JSON array、或多行 \n 分隔的 URL。
    """
    urls: list[str] = []
    seen: set[str] = set()

    def add_one(v: Any) -> None:
        if not v:
            return
        if isinstance(v, str):
            for line in v.splitlines():
                u = line.strip()
                if u and u.lower().startswith(("http://", "https://")) and u not in seen:
                    seen.add(u)
                    urls.append(u)
        elif isinstance(v, (list, tuple)):
            for item in v:
                add_one(item)
        elif isinstance(v, dict):
            for k in ("url", "file_url", "tmp_url", "text"):
                if k in v:
                    add_one(v[k])

    add_one(feishu.get("image_link"))
    add_one(feishu.get("main_images"))
    add_one(feishu.get("content_images"))
    add_one(product.get("pic_url"))
    return urls


def build_listing_draft(
    *,
    shop: Dict[str, Any],
    product: Dict[str, Any],
    feishu: Dict[str, Any],
    default_product_type: str = "PRODUCT",
) -> Dict[str, Any]:
    """三源合并 → listing draft(给前端表单 prefill 用)。

    Args:
        shop: amz_shop_list LEFT JOIN sp_shop_auth 一行(原始 column 名,如 Shop_Name)
        product: productList 一行(原始 column 名,如 brand_name)
        feishu: fs_data 一行(原始 column 名,如 final_title)
        default_product_type: 配置 listing.default_product_type

    Returns:
        {shop, source: {product, feishu}, listing} — 跟原 Node `buildDraft` 输出对齐
    """
    marketplace_id = shop.get("marketplace_id")
    currency = shop.get("Currency") or ""
    seller_id = shop.get("sp_seller_id")

    
    title = feishu.get("final_title") or ""
    bullets_raw = feishu.get("final_bullets") or ""
    bullets = _split_lines(bullets_raw)[:5]  
    description = _clean_description_text(feishu.get("final_description") or "")
    keywords = feishu.get("final_keywords") or feishu.get("search_terms") or ""

    
    pkg = {
        "lengthCm": _to_number(product.get("cg_package_length")),
        "widthCm": _to_number(product.get("cg_package_width")),
        "heightCm": _to_number(product.get("cg_package_height")),
        "grossWeightG": _to_number(product.get("cg_product_gross_weight")),
    }

    
    price = _to_number(feishu.get("unit_price_with_tax")) or _to_number(feishu.get("unit_price"))

    
    create_time = product.get("create_time")
    source_created_at = (
        create_time.isoformat() if isinstance(create_time, datetime) else (str(create_time) if create_time else None)
    )

    brand = product.get("brand_name") or "Oryven"  

    draft = {
        "shop": {
            "id": shop.get("id"),
            "shopName": shop.get("Shop_Name"),
            "marketplaceId": marketplace_id,
            "country": shop.get("country"),
            "currency": currency,
            "sellerId": seller_id,
            "spHasAuth": bool(shop.get("sp_has_auth")),
        },
        "source": {
            "product": {
                "sku": product.get("sku"),
                "spu": product.get("spu"),
                "productName": product.get("product_name"),
                "brandName": product.get("brand_name"),
                "categoryName": product.get("category_name"),
                "imageUrl": product.get("pic_url"),
                "purchaseCost": _to_number(product.get("cg_price")),
            },
            "feishu": {
                "configured": bool(feishu),
                "recordId": feishu.get("record_id"),
                "developer": feishu.get("developer"),
                "designer": feishu.get("designer"),
                "copyStatus": feishu.get("copy_status"),
                "imageStatus": feishu.get("image_status"),
                "uploadStoreStatus": feishu.get("upload_store_status"),
            },
        },
        "listing": {
            "sellerSku": product.get("sku"),
            "marketplaceId": marketplace_id,
            "sellerId": seller_id,
            "productType": default_product_type,
            "title": title,
            "brand": brand,
            "manufacturer": brand,
            "externalProductId": "",
            "externalProductIdType": "EAN",
            "bullets": bullets,
            "description": description,
            "keywords": keywords,
            "conditionType": "new_new",
            "fulfillmentChannelCode": "DEFAULT",
            "quantity": 0,
            "price": price,
            "currency": currency,
            "countryOfOrigin": "China",
            "material": "",
            "modelName": product.get("spu") or "",
            "unitCount": 1,
            "unitCountType": "count",
            "package": pkg,
            "images": _collect_images(feishu, product),
            "sourceCreatedAt": source_created_at,
        },
    }
    return draft


def _amazon_attr(value: Any, marketplace_id: Optional[str]) -> List[Dict[str, Any]]:
    """SP-API attribute value 包装 — 空值返 []。"""
    if value is None or value == "":
        return []
    return [{"value": value, "marketplace_id": marketplace_id}]


def _compact(obj: Dict[str, Any]) -> Dict[str, Any]:
    """去掉 value 为空数组的键(SP-API 不接受空 attribute)。"""
    return {k: v for k, v in obj.items() if v not in (None, [], "")}


def build_payload_from_draft(draft: Dict[str, Any]) -> Dict[str, Any]:
    """从 draft.listing 生成 SP-API putListingsItem payload(本地预览,不发请求)。

    原 Node:server.js `listingPayloadFromDraft` (722-790)
    """
    listing = draft.get("listing") if isinstance(draft.get("listing"), dict) else draft
    marketplace_id = listing.get("marketplaceId")
    pkg = listing.get("package") or {}

    has_dims = all(_to_number(pkg.get(k)) and _to_number(pkg.get(k)) > 0
                   for k in ("lengthCm", "widthCm", "heightCm"))
    has_weight = bool(_to_number(pkg.get("grossWeightG")) and _to_number(pkg.get("grossWeightG")) > 0)

    bullets = [b for b in (listing.get("bullets") or []) if b]
    images = listing.get("images") or []
    price = _to_number(listing.get("price"))

    unit_count_attr = []
    if listing.get("unitCount"):
        unit_count_attr = [{
            "value": _to_number(listing.get("unitCount")),
            "type": {"value": _normalize_unit_count_type(listing.get("unitCountType"))},
            "marketplace_id": marketplace_id,
        }]

    external_id_attr = []
    if listing.get("externalProductId"):
        external_id_attr = [{
            "value": listing.get("externalProductId"),
            "type": listing.get("externalProductIdType") or "EAN",
            "marketplace_id": marketplace_id,
        }]

    purchasable_offer = []
    if price:
        purchasable_offer = [{
            "marketplace_id": marketplace_id,
            "currency": listing.get("currency"),
            "our_price": [{"schedule": [{"value_with_tax": price}]}],
        }]

    pkg_dims = []
    if has_dims:
        pkg_dims = [{
            "length": {"value": _to_number(pkg["lengthCm"]), "unit": "centimeters"},
            "width": {"value": _to_number(pkg["widthCm"]), "unit": "centimeters"},
            "height": {"value": _to_number(pkg["heightCm"]), "unit": "centimeters"},
            "marketplace_id": marketplace_id,
        }]

    pkg_weight = []
    if has_weight:
        pkg_weight = [{
            "value": _to_number(pkg["grossWeightG"]),
            "unit": "grams",
            "marketplace_id": marketplace_id,
        }]

    main_img = []
    if images:
        main_img = _amazon_attr(images[0], marketplace_id)

    attributes = _compact({
        "item_name": _amazon_attr(listing.get("title"), marketplace_id),
        "brand": _amazon_attr(listing.get("brand"), marketplace_id),
        "manufacturer": _amazon_attr(listing.get("manufacturer"), marketplace_id),
        "model_name": _amazon_attr(listing.get("modelName"), marketplace_id),
        "bullet_point": [{"value": b, "marketplace_id": marketplace_id} for b in bullets],
        "product_description": _amazon_attr(_clean_description_text(listing.get("description")), marketplace_id),
        "generic_keyword": _amazon_attr(listing.get("keywords"), marketplace_id),
        "condition_type": _amazon_attr(listing.get("conditionType") or "new_new", marketplace_id),
        "country_of_origin": _amazon_attr(listing.get("countryOfOrigin"), marketplace_id),
        "material": _amazon_attr(listing.get("material"), marketplace_id),
        "unit_count": unit_count_attr,
        "externally_assigned_product_identifier": external_id_attr,
        "fulfillment_availability": [{
            "fulfillment_channel_code": listing.get("fulfillmentChannelCode") or "DEFAULT",
            "quantity": int(listing.get("quantity") or 0),
        }],
        "purchasable_offer": purchasable_offer,
        "item_package_dimensions": pkg_dims,
        "item_package_weight": pkg_weight,
        "main_product_image_locator": main_img,
    })

    return {
        "productType": listing.get("productType") or "PRODUCT",
        "requirements": "LISTING",
        "attributes": attributes,
    }


def _canon_attr(value: Any) -> str:
    """把一个 attribute value(通常是 [{value/marketplace_id/...}])规范成可比较字符串。

    dict 键排序,保证 {value:1, marketplace_id:x} 与 {marketplace_id:x, value:1} 相等。
    """
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def _attr_nonempty(value: Any) -> bool:
    """SP-API attribute 是否有实质值(空数组 / None / 空串都算无)。"""
    if value is None or value == "" or value == []:
        return False
    if isinstance(value, list):
        return any(v not in (None, "", {}, []) for v in value)
    return True


def diff_attributes_to_patches(
    base: Dict[str, Any],
    edited: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    base = base or {}
    edited = edited or {}
    patches: List[Dict[str, Any]] = []
    for key, new_val in edited.items():
        new_ok = _attr_nonempty(new_val)
        old_val = base.get(key)
        old_ok = _attr_nonempty(old_val)
        path = f"/attributes/{key}"
        if new_ok:
            if not old_ok:
                patches.append({"op": "add", "path": path, "value": new_val})
            elif _canon_attr(old_val) != _canon_attr(new_val):
                patches.append({"op": "replace", "path": path, "value": new_val})
            
        else:
            if old_ok:
                
                
                
                
                
                
                
                
                
                
                
                
                patches.append({"op": "delete", "path": path, "value": old_val})
    return patches






_PATCH_ERR_INDEX = re.compile(r"at index of\s+(\d+)", re.I)

_PATCH_ERR_HINTS: List[Tuple["re.Pattern[str]", str]] = [
    (re.compile(r"invalid empty value", re.I),
     "这条 patch 没带值。清空字段时必须带上线上当前值(Amazon 不接受不带 value 的 delete)"),
    (re.compile(r"invalid path", re.I),
     "属性路径不对:属性名拼错,或用了 /attributes/xxx/0/yyy 这种嵌套路径(Amazon 只认到属性这一层)"),
    (re.compile(r"no patches have been provided", re.I),
     "没有检测到任何改动"),
    (re.compile(r"missing or invalid parameters", re.I),
     "请求体不完整:缺 productType,或某条 patch 缺 op 字段"),
    (re.compile(r"unable to retrieve media content", re.I),
     "Amazon 抓不到这个图片地址 —— 图床没开公网或返回了非图片内容"),
]


def explain_patch_error(err_text: str, patches: List[Dict[str, Any]]) -> str:
    """把 Amazon 的 PATCH 400 原文翻成「哪个字段 + 什么毛病」。

    Amazon 只说 "at index of 0",不说是哪个属性 —— 这里按下标回查 patches 补上属性名。
    认不出来的原样返回,绝不编造解释。
    """
    txt = str(err_text or "")
    parts: List[str] = []

    m = _PATCH_ERR_INDEX.search(txt)
    if m:
        idx = int(m.group(1))
        if 0 <= idx < len(patches):
            p = patches[idx] or {}
            attr = str(p.get("path") or "").replace("/attributes/", "") or "?"
            parts.append(f"出问题的是第 {idx + 1} 条改动:属性「{attr}」(op={p.get('op')})")
        else:
            parts.append(f"Amazon 指向第 {idx + 1} 条改动,但本次只发了 {len(patches)} 条")

    for rx, hint in _PATCH_ERR_HINTS:
        if rx.search(txt):
            parts.append(hint)
            break

    return " —— ".join(parts) if parts else ""




def build_listing_draft_legacy(*, product, shop, feishu):  # noqa: D401
    """旧 stub 兼容入口(被 P0 之前的代码引用)。新代码用 build_listing_draft。"""
    return build_listing_draft(shop=shop, product=product, feishu=feishu)


def generate_payload(draft):  # noqa: D401
    """旧 stub 兼容入口。新代码用 build_payload_from_draft。"""
    return build_payload_from_draft(draft)


def normalize_attributes(*, product_type: str, marketplace_id: str, attributes: Dict[str, Any]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    return {"normalized": attributes, "changes": [], "issues": []}
