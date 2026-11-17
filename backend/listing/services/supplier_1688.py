"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import html
import os
import re
import statistics
from typing import Any, Dict, List, Optional

import requests

from config import config


def _cfg() -> Dict[str, Any]:
    return ((config.get("listing") or {}).get("taobao_1688")) or {}


def _api_key() -> Optional[str]:
    return (
        os.environ.get("LISTING_RAPIDAPI_1688_KEY")
        or os.environ.get("LISTING_RAPIDAPI_KEY")
        or os.environ.get("RAPIDAPI_KEY")
    )


def _host() -> str:
    return _cfg().get("api_host") or "taobao-1688-api1.p.rapidapi.com"


def _timeout() -> float:
    try:
        return int(os.getenv("LISTING_RAPIDAPI_TIMEOUT_MS") or _cfg().get("timeout_ms") or 30000) / 1000
    except Exception:
        return 30.0


def is_configured() -> bool:
    return bool(_api_key())


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    s = re.sub(r"[^\d.]", "", str(value))
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _first(d: Dict[str, Any], *keys: str) -> Any:
    """从多个可能的字段名里取第一个非空值(RapidAPI 包装层字段名不稳定)。"""
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, "", []):
            return d.get(k)
    return None


def _iter_dicts(value: Any, *, max_depth: int = 6):
    """Yield nested dict nodes from a RapidAPI payload without walking forever."""
    if max_depth < 0:
        return
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_dicts(child, max_depth=max_depth - 1)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_dicts(child, max_depth=max_depth - 1)


def _number_values(value: Any) -> List[float]:
    """Parse one or more decimal numbers from strings such as '¥7.70-¥13.75'."""
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)] if float(value) > 0 else []
    if isinstance(value, list):
        out: List[float] = []
        for item in value:
            out.extend(_number_values(item))
        return out
    if isinstance(value, dict):
        out: List[float] = []
        for item in value.values():
            out.extend(_number_values(item))
        return out
    out: List[float] = []
    for match in re.findall(r"\d+(?:\.\d+)?", str(value).replace(",", "")):
        try:
            num = float(match)
        except ValueError:
            continue
        if num > 0:
            out.append(num)
    return out


def _rapid_get(path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    key = _api_key()
    if not key:
        raise RuntimeError("1688 RapidAPI key 未配置(LISTING_RAPIDAPI_KEY / LISTING_RAPIDAPI_1688_KEY)")
    host = _host()
    res = requests.get(
        f"https://{host}{path}",
        params=params,
        headers={
            "x-rapidapi-host": host,
            "x-rapidapi-key": key,
            "Accept": "application/json",
        },
        timeout=_timeout(),
    )
    if res.status_code == 403:
        raise RuntimeError("1688 RapidAPI 403:该 RapidAPI 账号可能未订阅 taobao-1688,请订阅后重试")
    if res.status_code == 429:
        raise RuntimeError("1688 RapidAPI 429:请求过于频繁(套餐限流),请稍后再试")
    if res.status_code != 200:
        raise RuntimeError(f"1688 RapidAPI HTTP {res.status_code}: {res.text[:200]}")
    data = res.json() if res.content else {}
    
    if isinstance(data, dict) and data.get("success") is False:
        raise RuntimeError(f"1688 RapidAPI success=false (code={data.get('code')})")
    return data


_TAG_RE = re.compile(r"<[^>]+>")


def _clean_title(value: Any) -> str:
    """搜索结果标题里带 <font color=red>…</font> 高亮标签,去掉只留文字。"""
    return _TAG_RE.sub("", str(value or "")).strip()


def _extract_items(raw: Any) -> List[Any]:
    """统一取出候选数组 —— 关键词搜 data 是数组;以图搜 data.data 才是数组。"""
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    data = raw.get("data")
    if isinstance(data, dict):  
        inner = data.get("data")
        if isinstance(inner, list):
            return inner
        for k in ("products", "items", "result", "list"):
            if isinstance(data.get(k), list):
                return data[k]
        return []
    if isinstance(data, list):  
        return data
    for k in ("products", "items", "result", "list"):
        if isinstance(raw.get(k), list):
            return raw[k]
    return []


def _normalize_products(raw: Any) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    out: List[Dict[str, Any]] = []
    for it in _extract_items(raw):
        if not isinstance(it, dict):
            continue
        offer_id = str(_first(it, "offerId", "itemId", "item_id", "id") or "")
        low = _to_float(_first(it, "lowPrice", "price", "targetLowPrice", "priceMin"))
        high = _to_float(_first(it, "highPrice", "targetHighPrice", "priceMax")) or low
        link = _first(it, "link", "detailUrl", "url", "offerUrl")
        if not link and offer_id:
            link = f"https://detail.1688.com/offer/{offer_id}.html"
        out.append({
            "itemId": offer_id,
            "title": _clean_title(_first(it, "title", "translateTitle", "subject", "name")),
            "price": low,
            "highPrice": high,
            "sales": _to_float(_first(it, "days90SoldOut", "sales", "soldOut", "saleCount")),
            "moq": _to_float(_first(it, "beginQuantity", "moq", "minOrder")),
            "score": _first(it, "goodsScore", "score", "rating"),
            "image": str(_first(it, "imageUrl", "image", "pic", "picUrl") or ""),
            "url": str(link or ""),
        })
    return out


_DIM_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)\s*(cm|厘米|mm|毫米)?",
)
_WEIGHT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(kg|千克|公斤|g|克)", re.IGNORECASE)


def _extract_dims_weight(text: str) -> Dict[str, Any]:
    """从详情文本提取长宽高(cm)和重量(kg)。提不到返回空 —— 不猜。"""
    out: Dict[str, Any] = {"dimensionsCm": None, "weightKg": None, "textSample": (text or "")[:200]}
    if not text:
        return out
    m = _DIM_RE.search(text)
    if m:
        l, w, h = float(m.group(1)), float(m.group(2)), float(m.group(3))
        unit = (m.group(4) or "cm").lower()
        if unit in ("mm", "毫米"):
            l, w, h = l / 10, w / 10, h / 10
        out["dimensionsCm"] = {"length": round(l, 1), "width": round(w, 1), "height": round(h, 1)}
    wm = _WEIGHT_RE.search(text)
    if wm:
        val = float(wm.group(1))
        unit = wm.group(2).lower()
        out["weightKg"] = round(val / 1000, 3) if unit in ("g", "克") else round(val, 3)
    return out


def _detail_plain_text(value: Any) -> str:
    """See the collaboration README for environment and data scope."""
    if value is None:
        return ""
    if isinstance(value, str):
        text = html.unescape(value)
        text = _TAG_RE.sub(" ", text)
        text = text.replace('\\"', '"').replace("\\n", " ").replace("\\r", " ")
        return re.sub(r"\s+", " ", text).strip()
    if isinstance(value, dict):
        parts: List[str] = []
        for key in (
            "content", "offer_details", "offerDetails", "offer_detail",
            "description", "desc", "detailContent", "detailHtml",
        ):
            if key in value:
                text = _detail_plain_text(value.get(key))
                if text:
                    parts.append(text)
        return " ".join(parts)
    if isinstance(value, list):
        return " ".join(p for p in (_detail_plain_text(v) for v in value) if p)
    return str(value or "")


def _append_attribute_text(parts: List[str], value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            _append_attribute_text(parts, item)
        return
    if not isinstance(value, dict):
        return
    name = _first(value, "name", "attrName", "attributeName", "propName", "fidName")
    raw_val = _first(value, "value", "values", "attrValue", "attributeValue", "propValue")
    if isinstance(raw_val, list):
        raw_val = " ".join(str(v) for v in raw_val if v not in (None, ""))
    if name or raw_val:
        parts.append(f"{name or ''}:{raw_val or ''}")


def _detail_price_summary(data: Any) -> Dict[str, Optional[float]]:
    low_values: List[float] = []
    high_values: List[float] = []
    generic_values: List[float] = []
    for node in _iter_dicts(data):
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            lower_key = str(key).lower()
            if "price" not in lower_key:
                continue
            values = _number_values(value)
            if not values:
                continue
            if "low" in lower_key or "min" in lower_key:
                low_values.extend(values)
            elif "high" in lower_key or "max" in lower_key:
                high_values.extend(values)
            elif "ratio" not in lower_key and "rate" not in lower_key:
                generic_values.extend(values)
    all_values = low_values + high_values + generic_values
    if not all_values:
        return {"lowPrice": None, "highPrice": None, "avgPrice": None}
    low = min(low_values or generic_values or all_values)
    high = max(high_values or generic_values or low_values or all_values)
    if high < low:
        high = low
    return {
        "lowPrice": round(low, 2),
        "highPrice": round(high, 2),
        "avgPrice": round((low + high) / 2, 2),
    }


def image_search(image_url: str, *, limit: int = 8) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not image_url:
        raise RuntimeError("imageUrl 不能为空")
    path = _cfg().get("image_search_path") or "/1688/search-image"
    raw = _rapid_get(path, {"imgUrl": image_url})
    return _normalize_products(raw)[: max(1, limit)]


def keyword_search(keyword: str, *, limit: int = 8) -> List[Dict[str, Any]]:
    """关键词搜货(以图搜货无果时的中文品类词兜底)。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    path = _cfg().get("keyword_search_path") or "/1688/search-keyword"
    raw = _rapid_get(path, {"keyword": kw})
    return _normalize_products(raw)[: max(1, limit)]


def _detail_text_blob(data: Any) -> str:
    """从详情里抽出「带规格的文字」:属性表 + SKU 名(尺寸/重量常在这里),description 全是图不取。"""
    if not isinstance(data, dict):
        return str(data or "")
    om = data.get("offerModel") if isinstance(data.get("offerModel"), dict) else {}
    parts: List[str] = [str(om.get("subject") or "")]
    
    for node in _iter_dicts(data):
        if not isinstance(node, dict):
            continue
        for attr_key in (
            "featureAttributes",
            "offerAttribute",
            "productAttributes",
            "attributes",
            "attrs",
            "props",
            "skuAttributes",
        ):
            _append_attribute_text(parts, node.get(attr_key))
    
    for sku in (om.get("skuList") or []):
        if isinstance(sku, dict) and sku.get("name"):
            parts.append(str(sku["name"]))
    sm = data.get("skuModel")
    inner = (sm.get("skuModel") if isinstance(sm, dict) else None) or {}
    info = inner.get("skuInfoMap") or inner.get("skuInfoMapOriginal")
    if isinstance(info, dict):
        parts.extend(str(k) for k in info.keys())
    for key in (
        "detail", "details", "offer_details", "offerDetails", "offer_detail",
        "description", "desc", "detailContent", "detailHtml",
        "content", "richText", "richTextContent",
    ):
        text = _detail_plain_text(data.get(key))
        if text:
            parts.append(text)
    blob = " ".join(p for p in parts if p)
    return blob or str(data)


def _detail_supplier_name(data: Any) -> str:
    """See the collaboration README for environment and data scope."""
    if not isinstance(data, dict):
        return ""
    candidates = [
        data,
        data.get("offerModel") if isinstance(data.get("offerModel"), dict) else {},
        data.get("seller") if isinstance(data.get("seller"), dict) else {},
        data.get("supplier") if isinstance(data.get("supplier"), dict) else {},
        data.get("company") if isinstance(data.get("company"), dict) else {},
        data.get("shop") if isinstance(data.get("shop"), dict) else {},
    ]
    for node in candidates:
        if not isinstance(node, dict):
            continue
        for key in (
            "supplierName", "companyName", "sellerName", "shopName",
            "loginId", "company", "seller", "name",
        ):
            val = node.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def get_detail(item_id: str) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    if not item_id:
        return {"extracted": _extract_dims_weight("")}
    path = _cfg().get("detail_path") or "/1688/detail"
    try:
        raw = _rapid_get(path, {"itemId": str(item_id)})
    except Exception as exc:
        return {"extracted": _extract_dims_weight(""), "error": str(exc)}
    data = raw.get("data") if isinstance(raw, dict) else raw
    return {
        "extracted": _extract_dims_weight(_detail_text_blob(data)),
        "priceSummary": _detail_price_summary(data),
        "supplierName": _detail_supplier_name(data),
        "rawDetail": data if isinstance(data, dict) else {},
    }


class Supplier1688Unavailable(RuntimeError):
    """403/429 这类需要明确告知用户的硬错误(订阅/限流)。"""


def supply_estimate(
    image_url: str,
    *,
    limit: int = 8,
    detail_limit: int = 1,
    fallback_keyword: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    source = "image"
    img_err: Optional[str] = None
    try:
        products = image_search(image_url, limit=limit)
    except Exception as exc:
        msg = str(exc)
        if "403" in msg or "429" in msg:
            raise Supplier1688Unavailable(msg)
        products, img_err = [], msg

    
    if not products and fallback_keyword:
        try:
            products = keyword_search(fallback_keyword, limit=limit)
            if products:
                source = "keyword"
        except Exception as exc:
            img_err = img_err or str(exc)

    if not products:
        return {
            "count": 0, "avgPrice": None, "avgLowPrice": None, "avgHighPrice": None,
            "dimensionsCm": None, "weightKg": None, "products": [], "details": [],
            "source": "none",
            "note": f"1688 暂无候选(可手填成本):{img_err or '无匹配'}",
        }

    dims: Optional[Dict[str, Any]] = None
    weight: Optional[float] = None
    details: List[Dict[str, Any]] = []
    for p in products[: max(0, detail_limit)]:
        if not p.get("itemId"):
            continue
        d = get_detail(p["itemId"])
        price_summary = d.get("priceSummary") or {}
        if price_summary.get("lowPrice") is not None:
            p["price"] = price_summary.get("lowPrice")
        if price_summary.get("highPrice") is not None:
            p["highPrice"] = price_summary.get("highPrice")
        details.append({
            "itemId": p["itemId"],
            "extracted": d.get("extracted"),
            "priceSummary": price_summary,
            "supplierName": d.get("supplierName") or "",
            "rawDetail": d.get("rawDetail") or {},
        })
        ext = d.get("extracted") or {}
        if dims is None and ext.get("dimensionsCm"):
            dims = ext["dimensionsCm"]
        if weight is None and ext.get("weightKg"):
            weight = ext["weightKg"]

    lows = [p["price"] for p in products if p.get("price")]
    highs = [p["highPrice"] for p in products if p.get("highPrice")]
    avg_low = round(statistics.mean(lows), 2) if lows else None
    avg_high = round(statistics.mean(highs), 2) if highs else None
    if avg_low is not None and avg_high is not None:
        avg_price = round((avg_low + avg_high) / 2, 2)
    else:
        avg_price = avg_low or avg_high

    return {
        "count": len(products),
        "avgPrice": avg_price,
        "avgLowPrice": avg_low,
        "avgHighPrice": avg_high,
        "dimensionsCm": dims,
        "weightKg": weight,
        "products": products,
        "details": details,
        "source": source,  
        "fallbackKeyword": fallback_keyword if source == "keyword" else None,
    }
