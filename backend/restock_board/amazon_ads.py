"""Amazon Ads API 只读商品广告核验。

按店铺广告 profile + ASIN + Seller SKU 查询 Sponsored Products 的 Product Ad，
再以返回的 campaignId 回查活动。模块只发 POST list 请求，不提供任何写方法。
"""
from __future__ import annotations

import hashlib
import os
import time
from collections import OrderedDict
from datetime import datetime
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

import requests


_TOKEN_URL = "https://api.amazon.com/auth/o2/token"
_REGION_ENDPOINTS = {
    "NA": "https://advertising-api.amazon.com",
    "EU": "https://advertising-api-eu.amazon.com",
    "FE": "https://advertising-api-fe.amazon.com",
}
_PRODUCT_AD_MIME = "application/vnd.spProductAd.v3+json"
_CAMPAIGN_MIME = "application/vnd.spCampaign.v3+json"
_MAX_PAGES = 5
_PAGE_SIZE = 100
_TOKEN_CACHE: "OrderedDict[Tuple[str, str], Tuple[float, str]]" = OrderedDict()
_TOKEN_CACHE_LOCK = Lock()
_TOKEN_CACHE_MAX = 32


class AmazonAdsReadError(RuntimeError):
    """Amazon Ads 只读核验失败。"""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _campaign_budget(campaign: Dict[str, Any]) -> Optional[float]:
    budget = campaign.get("budget")
    if isinstance(budget, dict):
        return _number(
            budget.get("budget") or budget.get("amount") or budget.get("value")
        )
    return _number(budget or campaign.get("dailyBudget"))


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    return session


def _credentials() -> Tuple[str, str]:
    client_id = _text(os.getenv("ADS_API_CLIENT_ID"))
    client_secret = _text(os.getenv("ADS_API_CLIENT_SECRET"))
    if not client_id or not client_secret:
        raise AmazonAdsReadError("门户未配置 Amazon Ads API 应用凭证")
    return client_id, client_secret


def _access_token(auth: Dict[str, Any]) -> Tuple[str, str, str]:
    refresh_token = _text(auth.get("ads_refresh_token"))
    profile_id = _text(auth.get("ads_profile_id"))
    if not refresh_token or not profile_id:
        raise AmazonAdsReadError("当前店铺缺少有效的 Ads Token 或 Profile")
    client_id, client_secret = _credentials()
    token_fingerprint = hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()[:16]
    cache_key = (profile_id, token_fingerprint)
    now = time.time()
    with _TOKEN_CACHE_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[0] > now:
            _TOKEN_CACHE.move_to_end(cache_key)
            return cached[1], client_id, profile_id

    try:
        response = _session().post(
            _TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=15,
        )
    except requests.RequestException as exc:
        raise AmazonAdsReadError("Amazon Ads 授权服务暂时不可用") from exc
    if not response.ok:
        raise AmazonAdsReadError(f"Amazon Ads 授权失败（HTTP {response.status_code}）")
    try:
        payload = response.json()
        token = _text(payload.get("access_token"))
        expires_in = max(int(payload.get("expires_in") or 3600), 300)
    except (TypeError, ValueError, requests.JSONDecodeError) as exc:
        raise AmazonAdsReadError("Amazon Ads 授权响应无法识别") from exc
    if not token:
        raise AmazonAdsReadError("Amazon Ads 授权响应未返回访问令牌")

    with _TOKEN_CACHE_LOCK:
        _TOKEN_CACHE[cache_key] = (now + max(expires_in - 300, 60), token)
        _TOKEN_CACHE.move_to_end(cache_key)
        while len(_TOKEN_CACHE) > _TOKEN_CACHE_MAX:
            _TOKEN_CACHE.popitem(last=False)
    return token, client_id, profile_id


def _endpoint(auth: Dict[str, Any]) -> str:
    region = _text(auth.get("ads_region") or auth.get("region") or "NA").upper()
    return _REGION_ENDPOINTS.get(region, _REGION_ENDPOINTS["NA"])


def _list_resource(
    auth: Dict[str, Any],
    *,
    path: str,
    mime: str,
    result_key: str,
    body: Dict[str, Any],
) -> List[Dict[str, Any]]:
    token, client_id, profile_id = _access_token(auth)
    headers = {
        "Authorization": f"Bearer {token}",
        "Amazon-Advertising-API-ClientId": client_id,
        "Amazon-Advertising-API-Scope": profile_id,
        "Content-Type": mime,
        "Accept": mime,
    }
    rows: List[Dict[str, Any]] = []
    next_token = ""
    for _ in range(_MAX_PAGES):
        request_body = {**body, "maxResults": _PAGE_SIZE}
        if next_token:
            request_body["nextToken"] = next_token
        try:
            response = _session().post(
                f"{_endpoint(auth)}{path}",
                headers=headers,
                json=request_body,
                timeout=20,
            )
        except requests.RequestException as exc:
            raise AmazonAdsReadError("Amazon Ads 查询暂时不可用") from exc
        if not response.ok:
            raise AmazonAdsReadError(f"Amazon Ads 查询失败（HTTP {response.status_code}）")
        try:
            payload = response.json()
        except requests.JSONDecodeError as exc:
            raise AmazonAdsReadError("Amazon Ads 查询响应无法识别") from exc
        page = payload.get(result_key) if isinstance(payload, dict) else []
        page = page if isinstance(page, list) else []
        rows.extend(item for item in page if isinstance(item, dict))
        next_token = _text(payload.get("nextToken") if isinstance(payload, dict) else "")
        if not next_token or not page:
            break
    return rows


def fetch_offer_campaigns(
    auth: Dict[str, Any], *, asin: str, seller_sku: str
) -> Dict[str, Any]:
    """返回当前 profile 下精确匹配 ASIN + Seller SKU 的商品广告及活动。"""
    target_asin = _text(asin).upper()
    target_sku = _text(seller_sku).casefold()
    checked_at = datetime.now().isoformat(timespec="seconds")
    if not target_asin or not target_sku:
        return {
            "status": "unavailable",
            "checkedAt": checked_at,
            "detail": "缺少 ASIN 或 Seller SKU，无法精确核验广告。",
            "campaigns": [],
        }

    try:
        product_ads = _list_resource(
            auth,
            path="/sp/productAds/list",
            mime=_PRODUCT_AD_MIME,
            result_key="productAds",
            body={"asinFilter": {"include": [target_asin]}},
        )
        exact_ads = [
            item
            for item in product_ads
            if _text(item.get("asin")).upper() == target_asin
            and _text(item.get("sku")).casefold() == target_sku
            and _text(item.get("campaignId"))
        ]
        campaign_ids = list(
            dict.fromkeys(_text(item.get("campaignId")) for item in exact_ads)
        )
        campaign_rows: List[Dict[str, Any]] = []
        for start in range(0, len(campaign_ids), 100):
            campaign_rows.extend(
                _list_resource(
                    auth,
                    path="/sp/campaigns/list",
                    mime=_CAMPAIGN_MIME,
                    result_key="campaigns",
                    body={
                        "campaignIdFilter": {
                            "include": campaign_ids[start : start + 100]
                        }
                    },
                )
            )
    except AmazonAdsReadError as exc:
        return {
            "status": "unavailable",
            "checkedAt": checked_at,
            "detail": str(exc),
            "campaigns": [],
        }

    campaign_by_id = {
        _text(item.get("campaignId")): item
        for item in campaign_rows
        if _text(item.get("campaignId"))
    }
    ads_by_campaign: Dict[str, List[Dict[str, Any]]] = {}
    for item in exact_ads:
        ads_by_campaign.setdefault(_text(item.get("campaignId")), []).append(item)

    campaigns = []
    for campaign_id, ads in ads_by_campaign.items():
        campaign = campaign_by_id.get(campaign_id, {})
        campaigns.append(
            {
                "campaignId": campaign_id,
                "adGroupId": _text(ads[0].get("adGroupId")),
                "adId": _text(ads[0].get("adId")),
                "name": _text(campaign.get("name")),
                "state": _text(campaign.get("state")),
                "stateLevel": "campaign" if campaign else "advertised_product",
                "adState": " / ".join(
                    sorted({_text(item.get("state")) for item in ads if _text(item.get("state"))})
                ),
                "dailyBudget": _campaign_budget(campaign),
                "stateSource": "amazon_ads_api",
                "stateAt": checked_at,
                "productStateAt": checked_at,
                "reportPeriod": "",
            }
        )

    if campaigns:
        return {
            "status": "matched",
            "checkedAt": checked_at,
            "detail": f"已按 ASIN + Seller SKU 在线找到 {len(campaigns)} 个广告活动。",
            "campaigns": campaigns,
        }
    return {
        "status": "no_match",
        "checkedAt": checked_at,
        "detail": "已在线核对，当前 ASIN + Seller SKU 未找到商品广告。",
        "campaigns": [],
    }
