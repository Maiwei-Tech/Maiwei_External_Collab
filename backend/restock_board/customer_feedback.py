"""Amazon Customer Feedback review topics; read-only, bounded and cached."""

from collections import OrderedDict
from copy import deepcopy
from threading import Lock
import time
from typing import Any, Dict, Mapping
from urllib.parse import quote


_SUPPORTED_MARKETPLACES = {
    "ATVPDKIKX0DER",  
    "A1F83G8C2ARO7P",  
    "A1PA6795UKMFR9",  
    "A13V1IB3VIYZZH",  
    "APJ6JRA9NG5V4",  
    "A1RKKUPIHCS9HS",  
    "A1VC38T7YXB528",  
}
_CACHE: "OrderedDict[tuple[str, str, str], tuple[float, Dict[str, Any]]]" = OrderedDict()
_CACHE_TTL = 600.0
_CACHE_MAX = 128
_LOCK = Lock()
_PUBLIC_REVIEW_CACHE: "OrderedDict[tuple[str, str], tuple[float, Dict[str, Any]]]" = OrderedDict()


def _cache_get(key):
    with _LOCK:
        cached = _CACHE.get(key)
        if not cached:
            return None
        if time.time() - cached[0] >= _CACHE_TTL:
            del _CACHE[key]
            return None
        _CACHE.move_to_end(key)
        return dict(cached[1])


def _cache_set(key, value):
    with _LOCK:
        _CACHE[key] = (time.time(), dict(value))
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def _text(value: Any, limit: int = 500) -> str:
    return " ".join(str(value or "").split())[:limit]


def _topics(value: Any):
    output = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, Mapping):
            continue
        metrics = item.get("asinMetrics") if isinstance(item.get("asinMetrics"), Mapping) else {}
        snippets = [_text(snippet) for snippet in item.get("reviewSnippets") or []]
        output.append(
            {
                "topic": _text(item.get("topic"), 120),
                "mentions": metrics.get("numberOfMentions"),
                "occurrencePercentage": metrics.get("occurrencePercentage"),
                "starRatingImpact": metrics.get("starRatingImpact"),
                "snippets": [snippet for snippet in snippets if snippet][:3],
            }
        )
    return output[:5]


def _status(status: str, detail: str, **extra):
    return {
        "status": status,
        "detail": detail,
        "source": "Amazon Customer Feedback API",
        "positiveTopics": [],
        "negativeTopics": [],
        **extra,
    }


def fetch_review_insights(
    auth: Mapping[str, Any] | None,
    asin: str,
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Return official topic snippets, not a complete list of individual reviews."""
    asin = _text(asin, 10).upper()
    marketplace_id = _text((auth or {}).get("marketplace_id"), 32)
    seller_id = _text((auth or {}).get("seller_id"), 64)
    refresh_token = str((auth or {}).get("refresh_token") or "").strip()
    if not refresh_token or not marketplace_id:
        return _status("unavailable", "当前店铺未配置可用的 Amazon SP-API 授权。")
    if marketplace_id not in _SUPPORTED_MARKETPLACES:
        return _status("unsupported", "Amazon 评论洞察暂不支持当前站点。")

    key = (seller_id, marketplace_id, asin)
    if not force_refresh:
        cached = _cache_get(key)
        if cached is not None:
            return cached

    try:
        from listing.services import sp_api_client as spa

        response = spa.sp_api_request(
            refresh_token=refresh_token,
            marketplace_id=marketplace_id,
            region=str((auth or {}).get("region") or ""),
            path=f"/customerFeedback/2024-06-01/items/{quote(asin, safe='')}/reviews/topics",
            query={"marketplaceId": marketplace_id, "sortBy": "MENTIONS"},
        )
        topics = response.get("topics") if isinstance(response.get("topics"), Mapping) else {}
        positive = _topics(topics.get("positiveTopics"))
        negative = _topics(topics.get("negativeTopics"))
        result = _status(
            "available" if positive or negative else "no_data",
            (
                "Amazon 官方评论主题与原文片段；按周更新，仅提供代表性片段，不是全部评论。"
                if positive or negative
                else "Amazon 本次未返回可展示的评论主题或片段。"
            ),
            dateRange=response.get("dateRange") or None,
            positiveTopics=positive,
            negativeTopics=negative,
        )
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        result = _status(
            "forbidden" if status_code == 403 else "unavailable",
            (
                "当前 Amazon 应用缺少 Brand Analytics 权限，无法读取评论片段。"
                if status_code == 403
                else "Amazon 评论洞察本次查询失败，请稍后刷新重试。"
            ),
        )
    _cache_set(key, result)
    return result


_COUNTRY_BY_MARKETPLACE = {
    "ATVPDKIKX0DER": "US",
    "A1F83G8C2ARO7P": "GB",
    "A1PA6795UKMFR9": "DE",
    "A13V1IB3VIYZZH": "FR",
    "APJ6JRA9NG5V4": "IT",
    "A1RKKUPIHCS9HS": "ES",
    "A1VC38T7YXB528": "JP",
    "A2EUQ1WTGCTBG2": "CA",
    "A39IBJ37TRP1C6": "AU",
}


def fetch_public_reviews(
    auth: Mapping[str, Any] | None,
    asin: str,
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Read the current public review page; never return reviewer identities."""
    marketplace_id = _text((auth or {}).get("marketplace_id"), 32)
    country = _COUNTRY_BY_MARKETPLACE.get(marketplace_id)
    if not country:
        return {
            "status": "unsupported",
            "detail": "Amazon 前台评价抓取暂不支持当前站点。",
            "source": "Amazon 公开评价页",
            "reviews": [],
        }
    key = (marketplace_id, _text(asin, 10).upper())
    with _LOCK:
        cached = _PUBLIC_REVIEW_CACHE.get(key)
        if not force_refresh and cached and time.time() - cached[0] < 1800:
            _PUBLIC_REVIEW_CACHE.move_to_end(key)
            return deepcopy(cached[1])
    try:
        from listing.services.competitor_scraper import fetch_product_reviews

        reviews = fetch_product_reviews(key[1], country, limit=20)
        result = {
            "status": "available" if reviews else "no_data",
            "detail": (
                "Amazon 前台公开评价，按最新排序；当前页最多展示 20 条，不保证覆盖全部评价。"
                if reviews
                else "Amazon 前台本次未返回可解析的逐条评价。"
            ),
            "source": "Amazon 公开评价页",
            "reviews": reviews,
        }
    except Exception:
        result = {
            "status": "unavailable",
            "detail": "Amazon 前台评价本次读取失败或被页面限制，请使用右侧链接查看。",
            "source": "Amazon 公开评价页",
            "reviews": [],
        }
    with _LOCK:
        _PUBLIC_REVIEW_CACHE[key] = (time.time(), deepcopy(result))
        _PUBLIC_REVIEW_CACHE.move_to_end(key)
        while len(_PUBLIC_REVIEW_CACHE) > _CACHE_MAX:
            _PUBLIC_REVIEW_CACHE.popitem(last=False)
    return result
