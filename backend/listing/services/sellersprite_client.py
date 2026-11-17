"""卖家精灵 OpenAPI 后端直连客户端 —— 替代 RapidAPI 做「关键词选品」。

为什么是它而不是 SP-API:选品的命根子是**真实月销 units / 子体销量 amzUnit**,
亚马逊官方接口(SP-API)不提供,只有卖家精灵有。SP-API 只用于「ASIN→类目/详情」。

认证:HTTP header `secret-key: <API密钥>`(POST + JSON)。注意这把 **API 密钥**跟
MCP 用的密钥**不是同一把** —— 需在卖家精灵后台「获取密钥 / 我的密钥」里给 API
工具单独授权。密钥读环境变量 `SELLERSPRITE_SECRET_KEY`(不硬编码、不入库)。

返回形态:`research_products` 直接返 `data.items`(卖家精灵原生 item 形态),字段名
(units/nodeLabelPath/variations/weight/parent/imageUrl/bsr/unitsGr/sellerNation/…)
与 `ai_product_pool._map_item` 读取的完全一致 —— 拉数即可喂 `ingest_products`,
沿用全套硬过滤/避坑/同父去重,零字段映射。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import requests

API_HOST = "https://api.sellersprite.com"
_ENV_KEY = "SELLERSPRITE_SECRET_KEY"


_COUNTRY_TO_MARKET = {
    "GB": "UK", "UK": "UK", "US": "US", "DE": "DE", "FR": "FR", "IT": "IT",
    "ES": "ES", "CA": "CA", "IN": "IN", "MX": "MX", "BR": "BR", "AU": "AU",
    "AE": "AE", "JP": "JP",
}


def marketplace_for_country(country: str) -> str:
    """GB→UK,其余多为同名;识别不到默认 UK(我们主站)。"""
    return _COUNTRY_TO_MARKET.get((country or "").strip().upper(), "UK")


def _secret_key() -> str:
    key = (os.environ.get(_ENV_KEY) or "").strip()
    if key:
        return key
    
    
    cfg: Dict[str, Any] = {}
    try:
        from config import get_config

        cfg = get_config() or {}
    except Exception:
        cfg = {}
    key = (os.environ.get(_ENV_KEY) or "").strip()
    if key:
        return key
    
    try:
        return str(((cfg.get("sourcing") or {}).get("sellersprite_secret_key")) or "").strip()
    except Exception:
        return ""


def is_configured() -> bool:
    return bool(_secret_key())


def _timeout() -> float:
    try:
        return int(os.environ.get("SELLERSPRITE_TIMEOUT_MS", "40000")) / 1000
    except Exception:
        return 40.0


def _post(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """POST 卖家精灵 OpenAPI;成功返 data 段。失败抛 RuntimeError(带 code/message)。"""
    key = _secret_key()
    if not key:
        raise RuntimeError(
            "卖家精灵 API 密钥未配置:设置环境变量 SELLERSPRITE_SECRET_KEY "
            "(在卖家精灵后台「获取密钥」拿 API 密钥,并给对应工具授权;这把跟 MCP 的不是同一把)"
        )
    resp = requests.post(
        API_HOST + path,
        json=body,
        headers={"secret-key": key, "Content-Type": "application/json"},
        timeout=_timeout(),
    )
    if resp.status_code != 200:
        raise RuntimeError(f"卖家精灵 HTTP {resp.status_code}: {resp.text[:200]}")
    payload = resp.json() if resp.content else {}
    code = payload.get("code")
    if code not in ("OK", None):
        msg = payload.get("message") or ""
        if code == "ERROR_UNAUTHORIZED":
            raise RuntimeError(
                "卖家精灵 API 未授权(ERROR_UNAUTHORIZED):这把密钥没开 OpenAPI 权限。"
                "去后台「我的密钥」给它授权对应工具(product-research 等),或用「获取密钥」重取 API 密钥。"
            )
        raise RuntimeError(f"卖家精灵 API 错误 code={code} msg={msg}")
    return payload.get("data") or {}


def research_products(
    keyword: str,
    marketplace: str = "UK",
    *,
    min_units: Optional[int] = 31,
    min_amz_unit: Optional[int] = None,
    max_price: Optional[float] = None,
    min_price: Optional[float] = None,
    max_variations: Optional[int] = None,
    max_weight_g: Optional[float] = None,
    exclude_keywords: str = "",
    match_type: int = 2,
    size: int = 50,
    page: int = 1,
    order_field: str = "total_units",
    order_desc: bool = True,
    month: str = "",
) -> List[Dict[str, Any]]:
    """关键词选品 → 卖家精灵原生 item 列表(可直接喂 ai_product_pool.ingest_products)。

    质量闸尽量下推服务端(minUnits/minAmzUnit/maxWeights/maxVariations),省额度;
    ingest_products 会再复核一遍。weightUnit=g,与 max_weight_g 一致。
    """
    body: Dict[str, Any] = {
        "marketplace": marketplace,
        "keyword": keyword,
        "matchType": match_type,
        "page": max(1, int(page)),
        "size": max(1, min(100, int(size))),
        "variation": "Y",  
        "weightUnit": "g",
        "order": {"field": order_field, "desc": bool(order_desc)},
    }
    if min_units is not None:
        body["minUnits"] = int(min_units)
    if min_amz_unit is not None:
        body["minAmzUnit"] = int(min_amz_unit)
    if max_price is not None:
        body["maxPrice"] = float(max_price)
    if min_price is not None:
        body["minPrice"] = float(min_price)
    if max_variations is not None:
        body["maxVariations"] = int(max_variations)
    if max_weight_g is not None:
        body["maxWeights"] = float(max_weight_g)
    if exclude_keywords:
        body["excludeKeywords"] = exclude_keywords
    if month:
        body["month"] = month
    data = _post("/v1/product/research", body)
    items = data.get("items")
    return items if isinstance(items, list) else []


def competitor_lookup(
    asins: List[str],
    marketplace: str = "UK",
    *,
    variation: str = "N",
    size: int = 40,
) -> List[Dict[str, Any]]:
    """查竞品:ASIN 列表(最多 40)→ 原生 item(含 nodeLabelPath 类目 + units/BSR)。

    注:「ASIN→类目/详情」也可走 SP-API 官方目录(免费),此方法用于需要 units 的场景。
    """
    clean = [str(a or "").strip().upper() for a in (asins or []) if str(a or "").strip()][:40]
    if not clean:
        return []
    data = _post("/v1/product/competitor-lookup", {
        "marketplace": marketplace,
        "asins": clean,
        "variation": variation,
        "page": 1,
        "size": max(1, min(40, int(size))),
    })
    items = data.get("items")
    return items if isinstance(items, list) else []
