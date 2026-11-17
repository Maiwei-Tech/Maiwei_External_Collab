from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
from datetime import datetime, time as day_time, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import requests

try:
    from Crypto.Cipher import AES
except Exception:  
    AES = None

from config import config


CN_TZ = ZoneInfo("Asia/Shanghai")
logger = logging.getLogger(__name__)
PH_ABANDONED_PRODUCT_TAG_NAME = "\u5f03\u7528\u4ea7\u54c1\uff08\u4e0d\u518d\u4e0a\u67b6\uff09"
PH_ABANDONED_PRODUCT_TAG_ID = "907725351556795580"

_LINGXING_API_DOMAIN = "https://openapi.lingxing.com"
_LINGXING_PRODUCT_LIST_PATH = "/erp/sc/data/local_inventory/productList"
_LINGXING_TIMEOUT_SECONDS = 20
_LINGXING_PAGE_LENGTH = 1000
_CACHE_TTL_SECONDS = 1800.0

_TOKEN_CACHE: Dict[str, Any] = {}
_ABANDONED_SKU_CACHE: Dict[Tuple[int, int], Tuple[float, Set[str], Dict[str, Any]]] = {}


def safe_request_error(exc: Exception) -> str:
    """Never serialize exception text: requests embeds signed URLs in it."""
    error = type(exc).__name__
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.RequestException) and response is not None:
        error += f" status={response.status_code}"
    return error


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _credentials() -> Optional[Tuple[str, str]]:
    cfg = config.get("lingxing_openapi") or config.get("lingxing_api") or {}
    app_id = (
        os.getenv("LINGXING_APP_ID")
        or os.getenv("LX_APP_ID")
        or cfg.get("app_id")
        or cfg.get("appId")
    )
    app_secret = (
        os.getenv("LINGXING_APP_SECRET")
        or os.getenv("LX_APP_SECRET")
        or cfg.get("app_secret")
        or cfg.get("appSecret")
    )
    if not app_id or not app_secret:
        return None
    return str(app_id), str(app_secret)


def _aes_ecb_pkcs5_encrypt(key: bytes, plaintext: bytes) -> bytes:
    if AES is None:
        raise RuntimeError("Crypto.Cipher.AES is required for Lingxing OpenAPI signature")
    if len(key) >= 16:
        key_padded = key[:16]
    else:
        key_padded = key + (b"\0" * (16 - len(key)))
    cipher = AES.new(key_padded, AES.MODE_ECB)
    pad_len = 16 - (len(plaintext) % 16)
    return cipher.encrypt(plaintext + bytes([pad_len] * pad_len))


def _format_sign_params(params: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in sorted(params.keys()):
        value = params[key]
        if isinstance(value, str) and value.strip() == "":
            continue
        if value is None:
            parts.append(f"{key}=null")
        elif isinstance(value, bool):
            parts.append(f"{key}={'true' if value else 'false'}")
        elif isinstance(value, (dict, list)):
            parts.append(f"{key}={json.dumps(value, separators=(',', ':'), ensure_ascii=False)}")
        else:
            parts.append(f"{key}={str(value)}")
    return "&".join(parts)


def _generate_sign(params: Dict[str, Any], app_id: str) -> str:
    raw = _format_sign_params(params)
    md5_hex = hashlib.md5(raw.encode("utf-8")).hexdigest().upper()
    encrypted = _aes_ecb_pkcs5_encrypt(app_id.encode("utf-8"), md5_hex.encode("utf-8"))
    return quote_plus(base64.b64encode(encrypted).decode("utf-8"))


def _get_access_token(app_id: str, app_secret: str) -> Optional[str]:
    now = time.time()
    cache_key = f"{app_id}:{hashlib.sha1(app_secret.encode('utf-8')).hexdigest()}"
    cached = _TOKEN_CACHE.get(cache_key)
    if cached and cached.get("expires_at", 0) > now:
        return cached.get("token")
    resp = requests.post(
        f"{_LINGXING_API_DOMAIN}/api/auth-server/oauth/access-token",
        data={"appId": app_id, "appSecret": app_secret},
        timeout=_LINGXING_TIMEOUT_SECONDS,
        proxies={},
    )
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data") if isinstance(payload, dict) else {}
    token = payload.get("access_token") if isinstance(payload, dict) else None
    token = token or (data or {}).get("access_token")
    if not token:
        raise RuntimeError("Lingxing token response missing access_token")
    expires_in = _to_float((data or {}).get("expires_in") or payload.get("expires_in") or 7200, 7200)
    _TOKEN_CACHE[cache_key] = {
        "token": token,
        "expires_at": now + max(300, expires_in - 120),
    }
    return token


def _openapi_post(path: str, body: Dict[str, Any], *, timeout: float = _LINGXING_TIMEOUT_SECONDS) -> Dict[str, Any]:
    credentials = _credentials()
    if not credentials:
        raise RuntimeError("Lingxing OpenAPI credentials are not configured")
    app_id, app_secret = credentials
    token = _get_access_token(app_id, app_secret)
    public_params = {
        "access_token": token,
        "app_key": app_id,
        "timestamp": str(int(time.time())),
    }
    sign = _generate_sign({**public_params, **body}, app_id)
    resp = requests.post(
        f"{_LINGXING_API_DOMAIN}{path}",
        params={**public_params, "sign": sign},
        json=body,
        headers={"Content-Type": "application/json; charset=utf-8", "X-API-VERSION": "2"},
        timeout=timeout,
        proxies={},
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict):
        raise RuntimeError("Lingxing OpenAPI returned non-object payload")
    code = payload.get("code")
    if code not in (None, 0, "0"):
        raise RuntimeError("Lingxing OpenAPI rejected request")
    return payload


def _response_items(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = payload.get("data")
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("list", "rows", "records", "items", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
    for key in ("list", "rows", "records", "items"):
        value = payload.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
    return []


def _response_total(payload: Dict[str, Any]) -> int:
    total = payload.get("total")
    data = payload.get("data")
    if total is None and isinstance(data, dict):
        total = data.get("total") or data.get("total_num") or data.get("count")
    try:
        return int(total or 0)
    except (TypeError, ValueError):
        return 0


def _has_abandoned_tag(row: Dict[str, Any]) -> bool:
    tags = row.get("global_tags")
    if tags in (None, "", []):
        return False
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except json.JSONDecodeError:
            return PH_ABANDONED_PRODUCT_TAG_NAME in tags or PH_ABANDONED_PRODUCT_TAG_ID in tags
    text_value = json.dumps(tags, ensure_ascii=False, default=str)
    return PH_ABANDONED_PRODUCT_TAG_NAME in text_value or PH_ABANDONED_PRODUCT_TAG_ID in text_value


def ph_opening_window_timestamps(
    opening_window_days: int,
    exclude_recent_days: int,
    *,
    now: Optional[datetime] = None,
) -> Tuple[int, int]:
    base = now.astimezone(CN_TZ) if now and now.tzinfo else (now or datetime.now(CN_TZ))
    today = base.date()
    start_dt = datetime.combine(today - timedelta(days=opening_window_days), day_time.min, tzinfo=CN_TZ)
    end_dt = datetime.combine(today - timedelta(days=exclude_recent_days), day_time.min, tzinfo=CN_TZ)
    return int(start_dt.timestamp()), int(end_dt.timestamp()) - 1


def get_ph_abandoned_product_skus(
    opening_window_days: int,
    exclude_recent_days: int,
    *,
    ttl_seconds: float = _CACHE_TTL_SECONDS,
) -> Tuple[Set[str], Dict[str, Any]]:
    start_ts, end_ts = ph_opening_window_timestamps(opening_window_days, exclude_recent_days)
    cache_key = (start_ts, end_ts)
    now_ts = time.time()
    cached = _ABANDONED_SKU_CACHE.get(cache_key)
    if cached and now_ts - cached[0] < ttl_seconds:
        skus, meta = cached[1], dict(cached[2])
        meta["cached"] = True
        return set(skus), meta

    skus: Set[str] = set()
    offset = 0
    pages = 0
    fetched = 0
    total = 0
    ok = True
    error = ""
    try:
        while True:
            body = {
                "offset": offset,
                "length": _LINGXING_PAGE_LENGTH,
                "create_time_start": start_ts,
                "create_time_end": end_ts,
            }
            payload = _openapi_post(_LINGXING_PRODUCT_LIST_PATH, body, timeout=60)
            rows = _response_items(payload)
            total = _response_total(payload)
            pages += 1
            fetched += len(rows)
            for row in rows:
                sku = str(row.get("sku") or "").strip()
                if sku and _has_abandoned_tag(row):
                    skus.add(sku)
            if not rows or (total and offset + len(rows) >= total):
                break
            offset += _LINGXING_PAGE_LENGTH
            time.sleep(0.12)
    except Exception as exc:  # noqa: BLE001
        ok = False
        
        error = safe_request_error(exc)
        logger.warning("event=ph.abandoned_tags.failed error=%s", error)

    meta = {
        "ok": ok,
        "source": "lingxing_openapi",
        "tag_name": PH_ABANDONED_PRODUCT_TAG_NAME,
        "tag_id": PH_ABANDONED_PRODUCT_TAG_ID,
        "window": {"create_time_start": start_ts, "create_time_end": end_ts},
        "total": total,
        "fetched": fetched,
        "pages": pages,
        "matched": len(skus),
        "cached": False,
        "error": error,
        "generated_at": datetime.now(CN_TZ).isoformat(),
    }
    _ABANDONED_SKU_CACHE[cache_key] = (now_ts, set(skus), dict(meta))
    return skus, meta
