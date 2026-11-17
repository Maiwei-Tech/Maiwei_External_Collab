"""See the collaboration README for environment and data scope."""
import base64
import hashlib
import json
import os
import time as _time
from datetime import datetime, timedelta
from mwkj2_api.reporting_groups import reporting_team_condition
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Query
import logging
import requests
from mwkj2_api.ph_product_tag_exclusions import safe_request_error
from sqlalchemy import text
from restock_board.sp_storage import sp_config_table, sp_storage_v2_enabled
from sqlalchemy.orm import Session
try:
    from Crypto.Cipher import AES
except Exception:  
    AES = None

from perf_cache import cached_endpoint
from config import config
from database import get_db
from auth.models import User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user


from mwkj2_api.inventory_router import (
    _get_engine,
    connect_with_retry,
    _resolve_sid_filter,
    _sid_in_clause,
    _in_clause,
)
from portal.menu_access import require_amz_access

router = APIRouter(
    prefix="/api", tags=["mwkj2-ads-overview-兼容"],
    dependencies=[Depends(require_amz_access)],  
)


_ADS_OVERVIEW_CACHE_TTL_SECONDS = 600.0
_ADS_OVERVIEW_CACHE_MAX_SIZE = 160
_ADS_OVERVIEW_CACHE: Dict[tuple, tuple] = {}
_LINGXING_API_DOMAIN = "https://openapi.lingxing.com"
_LINGXING_OPENAPI_TIMEOUT_SECONDS = 8
_LINGXING_TOKEN_CACHE: Dict[str, Any] = {}


def _active_ads_state_sql(
    alias: str = "d",
    fields: tuple = ("state", "campaign_state_info", "ad_group_state_info"),
) -> str:
    inactive_text = (
        "paused", "archived", "deleted", "disabled", "ended",
        "暂停", "关闭", "归档", "删除", "停用", "已结束",
    )
    clauses: List[str] = []
    for field in fields:
        expr = f"COALESCE({alias}.{field}, '')"
        clauses.append(
            f"LOWER({expr}) NOT IN ('paused', 'archived', 'deleted', 'disabled', 'ended')"
        )
        for idx, _value in enumerate(inactive_text):
            clauses.append(f"LOWER({expr}) NOT LIKE LOWER(:inactive_ad_state_{field}_{idx})")
    return " AND ".join(clauses)


def _bind_inactive_ads_state_params(params: Dict[str, Any]) -> None:
    inactive_text = (
        "paused", "archived", "deleted", "disabled", "ended",
        "暂停", "关闭", "归档", "删除", "停用", "已结束",
    )
    for field in ("state", "campaign_state_info", "ad_group_state_info", "serving_status"):
        for idx, value in enumerate(inactive_text):
            params[f"inactive_ad_state_{field}_{idx}"] = f"%{value}%"


def _inactive_ad_state_reason(*values: Any) -> Optional[str]:
    inactive_tokens = (
        "paused", "archived", "deleted", "disabled", "ended",
        "暂停", "关闭", "归档", "删除", "停用", "已结束",
    )
    for value in values:
        text_value = str(value or "").strip()
        if not text_value:
            continue
        lowered = text_value.lower()
        if lowered in {"paused", "archived", "deleted", "disabled", "ended"}:
            return text_value
        if any(token.lower() in lowered for token in inactive_tokens):
            return text_value
    return None


def _lingxing_openapi_credentials() -> Optional[tuple]:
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


def _lingxing_aes_ecb_pkcs5_encrypt(key: bytes, plaintext: bytes) -> bytes:
    if AES is None:
        raise RuntimeError("Crypto.Cipher.AES is required for Lingxing OpenAPI signature")
    if len(key) >= 16:
        key_padded = key[:16]
    else:
        pad_len = 16 - (len(key) % 16)
        key_padded = key + (b"\0" * pad_len)
    cipher = AES.new(key_padded, AES.MODE_ECB)
    pad_len = 16 - (len(plaintext) % 16)
    if pad_len == 0:
        pad_len = 16
    return cipher.encrypt(plaintext + bytes([pad_len] * pad_len))


def _generate_lingxing_sign(params: Dict[str, Any], app_id: str) -> str:
    filtered = {k: v for k, v in params.items() if not (isinstance(v, str) and v.strip() == "")}
    parts = []
    for key in sorted(filtered.keys()):
        value = filtered[key]
        if value is None:
            parts.append(f"{key}=null")
        elif isinstance(value, bool):
            parts.append(f"{key}={'true' if value else 'false'}")
        elif isinstance(value, (dict, list)):
            parts.append(f"{key}={json.dumps(value, separators=(',', ':'), ensure_ascii=False)}")
        else:
            parts.append(f"{key}={str(value)}")
    md5_hex = hashlib.md5("&".join(parts).encode("utf-8")).hexdigest().upper()
    encrypted = _lingxing_aes_ecb_pkcs5_encrypt(app_id.encode("utf-8"), md5_hex.encode("utf-8"))
    return quote_plus(base64.b64encode(encrypted).decode("utf-8"))


def _get_lingxing_access_token(
    app_id: str,
    app_secret: str,
    proxies: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    now = _time.time()
    cache_key = f"{app_id}:{hashlib.sha1(app_secret.encode('utf-8')).hexdigest()}"
    cached = _LINGXING_TOKEN_CACHE.get(cache_key)
    if cached and cached.get("expires_at", 0) > now:
        return cached.get("token")
    try:
        resp = requests.post(
            f"{_LINGXING_API_DOMAIN}/api/auth-server/oauth/access-token",
            data={"appId": app_id, "appSecret": app_secret},
            timeout=_LINGXING_OPENAPI_TIMEOUT_SECONDS,
            proxies=proxies if proxies is not None else {},
        )
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else {}
        token = payload.get("access_token") if isinstance(payload, dict) else None
        token = token or (data or {}).get("access_token")
        expires_in = _to_float((data or {}).get("expires_in") or payload.get("expires_in") or 7200)
        if not token:
            return None
        _LINGXING_TOKEN_CACHE[cache_key] = {
            "token": token,
            "expires_at": now + max(300, expires_in - 120),
        }
        return token
    except Exception as exc:
        logging.getLogger(__name__).warning("event=lingxing.token_failed error=%s", safe_request_error(exc))
        return None


def _lingxing_openapi_post(
    path: str,
    business_params: Dict[str, Any],
    timeout: Optional[float] = None,
    
    
    proxies: Optional[Dict[str, str]] = None,
    preserve_error_codes: tuple[str, ...] = (),
) -> Optional[Dict[str, Any]]:
    credentials = _lingxing_openapi_credentials()
    if not credentials:
        return None
    app_id, app_secret = credentials
    token = _get_lingxing_access_token(app_id, app_secret, proxies=proxies)
    if not token:
        return None
    public_params = {
        "access_token": token,
        "app_key": app_id,
        "timestamp": str(int(_time.time())),
    }
    sign = _generate_lingxing_sign({**public_params, **business_params}, app_id)
    try:
        resp = requests.post(
            f"{_LINGXING_API_DOMAIN}{path}",
            params={**public_params, "sign": sign},
            json=business_params,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "X-API-VERSION": "2",
            },
            timeout=timeout or _LINGXING_OPENAPI_TIMEOUT_SECONDS,
            proxies=proxies if proxies is not None else {},
        )
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("code") not in (None, 0, "0"):
            return payload if str(payload.get("code")) in preserve_error_codes else None
        return payload if isinstance(payload, dict) else None
    except Exception as exc:
        logging.getLogger(__name__).warning("event=lingxing.request_failed error=%s", safe_request_error(exc))
        return None


def _lingxing_response_items(payload: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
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


def _campaign_id_text(value: Any) -> str:
    return str(value or "").strip()


def _fetch_lingxing_sp_campaign_state_map(
    sid: Any,
    profile_id: Any,
    campaign_ids: List[str],
) -> Dict[str, Dict[str, Any]]:
    wanted = {_campaign_id_text(x) for x in campaign_ids if _campaign_id_text(x)}
    if not wanted or not sid or not profile_id:
        return {}
    state_by_id: Dict[str, Dict[str, Any]] = {}
    try:
        int(sid)
        int(profile_id)
    except (TypeError, ValueError):
        return {}
    for state in ("enabled", "paused", "archived"):
        seen_pages = set()
        for page in range(20):
            offset = page * 100
            request_body = {
                "sid": int(sid),
                "profile_id": int(profile_id),
                "state": state,
                "offset": offset,
                "length": 100,
            }
            payload = None
            items: List[Dict[str, Any]] = []
            for path in ("/pb/openapi/newad/spCampaigns", "/pb/openapi1/newad/spCampaigns"):
                payload = _lingxing_openapi_post(path, request_body)
                items = _lingxing_response_items(payload)
                if payload is not None:
                    break
            if not items:
                break
            page_ids = tuple(
                _campaign_id_text(item.get("campaign_id") or item.get("campaignId") or item.get("id"))
                for item in items
            )
            if page_ids in seen_pages:
                break
            seen_pages.add(page_ids)
            for item in items:
                campaign_id = _campaign_id_text(
                    item.get("campaign_id")
                    or item.get("campaignId")
                    or item.get("id")
                )
                if campaign_id in wanted:
                    state_by_id[campaign_id] = item
            if wanted.issubset(state_by_id.keys()) or len(items) < 100:
                break
        if wanted.issubset(state_by_id.keys()):
            break
    return state_by_id


def _lingxing_campaign_id(row: Dict[str, Any]) -> str:
    return _campaign_id_text(row.get("campaign_id") or row.get("campaignId") or row.get("id"))


def _lingxing_campaign_name(row: Dict[str, Any]) -> str:
    return str(row.get("name") or row.get("campaign_name") or row.get("campaignName") or "").strip()


def _fetch_lingxing_sp_campaigns_for_product(
    sid: Any,
    profile_id: Any,
    identity_values: List[Any],
) -> List[Dict[str, Any]]:
    tokens = {
        str(value or "").strip().upper()
        for value in identity_values
        if str(value or "").strip()
    }
    tokens = {token for token in tokens if len(token) >= 4}
    if not tokens or not sid or not profile_id:
        return []
    try:
        int(sid)
        int(profile_id)
    except (TypeError, ValueError):
        return []

    matched: Dict[str, Dict[str, Any]] = {}
    
    
    for state in ("enabled", "paused"):
        seen_pages = set()
        for page in range(20):
            offset = page * 100
            request_body = {
                "sid": int(sid),
                "profile_id": int(profile_id),
                "state": state,
                "offset": offset,
                "length": 100,
            }
            payload = None
            items: List[Dict[str, Any]] = []
            for path in ("/pb/openapi/newad/spCampaigns", "/pb/openapi1/newad/spCampaigns"):
                payload = _lingxing_openapi_post(path, request_body)
                items = _lingxing_response_items(payload)
                if payload is not None:
                    break
            if not items:
                break
            page_ids = tuple(_lingxing_campaign_id(item) for item in items)
            if page_ids in seen_pages:
                break
            seen_pages.add(page_ids)
            for item in items:
                campaign_id = _lingxing_campaign_id(item)
                campaign_name = _lingxing_campaign_name(item).upper()
                if campaign_id and any(token in campaign_name for token in tokens):
                    matched[campaign_id] = item
            if len(items) < 100:
                break
    return list(matched.values())


def _apply_lingxing_campaign_state_map(
    campaigns: List[Dict[str, Any]],
    state_by_id: Dict[str, Dict[str, Any]],
) -> None:
    for item in campaigns:
        campaign_id = _campaign_id_text(item.get("campaign_id"))
        if not campaign_id or campaign_id not in state_by_id:
            continue
        state_row = state_by_id[campaign_id]
        api_state = (
            state_row.get("state")
            or state_row.get("campaign_state")
            or state_row.get("status")
            or state_row.get("serving_status")
        )
        serving_status = state_row.get("serving_status")
        closed_reason = _inactive_ad_state_reason(api_state, serving_status)
        item["state"] = api_state or item.get("state")
        item["campaign_state"] = api_state or item.get("campaign_state")
        item["serving_status"] = serving_status or item.get("serving_status")
        item["state_source"] = "lingxing_api"
        item["is_closed"] = bool(closed_reason)
        item["closed_reason"] = closed_reason


def _merge_lingxing_campaign_states(campaigns: List[Dict[str, Any]]) -> None:
    grouped: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in campaigns:
        campaign_id = _campaign_id_text(item.get("campaign_id"))
        sid = item.get("sid")
        profile_id = item.get("ads_profile_id") or item.get("profile_id")
        if not campaign_id or not sid or not profile_id:
            continue
        grouped.setdefault((str(sid), str(profile_id)), []).append(item)
    for (sid, profile_id), group_items in grouped.items():
        state_by_id = _fetch_lingxing_sp_campaign_state_map(
            sid,
            profile_id,
            [_campaign_id_text(item.get("campaign_id")) for item in group_items],
        )
        if state_by_id:
            _apply_lingxing_campaign_state_map(group_items, state_by_id)


def _lingxing_campaign_detail_item(row: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    state = row.get("state") or row.get("campaign_state") or row.get("status") or row.get("serving_status")
    serving_status = row.get("serving_status")
    closed_reason = _inactive_ad_state_reason(state, serving_status)
    return {
        "shop_name": context.get("shop_name"),
        "sid": context.get("sid"),
        "ads_profile_id": context.get("ads_profile_id") or context.get("profile_id"),
        "currency": context.get("currency") or "",
        "asin": context.get("asin"),
        "ad_sku": context.get("ad_sku"),
        "campaign_id": _lingxing_campaign_id(row) or None,
        "ad_group_id": None,
        "ad_id": None,
        "campaign_name": _lingxing_campaign_name(row) or None,
        "ad_group_name": None,
        "targeting_type": row.get("targeting_type") or row.get("targetingType") or None,
        "match_type": None,
        "keyword_text": None,
        "placement": None,
        "bidding_strategy": None,
        "state": state or None,
        "campaign_state": state or None,
        "ad_group_state": None,
        "serving_status": serving_status or None,
        "state_source": "lingxing_api",
        "is_closed": bool(closed_reason),
        "closed_reason": closed_reason,
        "daily_budget": _positive_float(row.get("daily_budget") or row.get("dailyBudget")),
        "ad_group_default_bid": None,
        "bid": None,
        "cost": 0.0,
        "sales": 0.0,
        "orders": 0,
        "units": 0,
        "impressions": 0,
        "clicks": 0,
        "acos": 0.0,
        "cpc": 0.0,
        "ctr": 0.0,
        "cvr": 0.0,
        "first_report_date": None,
        "last_report_date": None,
        "included_in_daily": False,
    }


def _merge_lingxing_product_campaigns(
    campaigns: List[Dict[str, Any]],
    lingxing_rows: List[Dict[str, Any]],
    context: Dict[str, Any],
) -> None:
    existing_by_id: Dict[str, Dict[str, Any]] = {}
    for item in campaigns:
        campaign_id = _campaign_id_text(item.get("campaign_id"))
        if campaign_id:
            existing_by_id[campaign_id] = item

    state_by_id: Dict[str, Dict[str, Any]] = {}
    for row in lingxing_rows:
        campaign_id = _lingxing_campaign_id(row)
        if not campaign_id:
            continue
        state_by_id[campaign_id] = row
        existing = existing_by_id.get(campaign_id)
        if existing:
            if not existing.get("campaign_name"):
                existing["campaign_name"] = _lingxing_campaign_name(row) or None
            continue
        item = _lingxing_campaign_detail_item(row, context)
        campaigns.append(item)
        existing_by_id[campaign_id] = item

    if state_by_id:
        _apply_lingxing_campaign_state_map(campaigns, state_by_id)


def _campaign_context_from_items(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    for item in items:
        if item.get("sid") and (item.get("ads_profile_id") or item.get("profile_id")):
            return {
                "shop_name": item.get("shop_name"),
                "sid": item.get("sid"),
                "ads_profile_id": item.get("ads_profile_id") or item.get("profile_id"),
                "currency": item.get("currency") or "",
                "asin": item.get("asin"),
                "ad_sku": item.get("ad_sku"),
            }
    return {}


def _cache_scope_value(scope: Optional[List[Any]]) -> Any:
    if scope is None:
        return "all"
    return tuple(sorted(str(v) for v in scope))


def _ads_cache_key(endpoint: str, current_user: User, scope: Any, **params: Any) -> tuple:
    user_key = (
        getattr(current_user, "id", None)
        or getattr(current_user, "username", None)
        or getattr(current_user, "email", None)
        or "anonymous"
    )
    normalized_params = tuple(sorted((k, str(v)) for k, v in params.items()))
    return (endpoint, str(user_key), scope, normalized_params)


def _cache_get(key: tuple) -> Optional[Dict[str, Any]]:
    cached = _ADS_OVERVIEW_CACHE.get(key)
    if cached is None:
        return None
    created_at, result = cached
    if _time.time() - created_at < _ADS_OVERVIEW_CACHE_TTL_SECONDS:
        return result
    _ADS_OVERVIEW_CACHE.pop(key, None)
    return None


def _cache_set(key: tuple, result: Dict[str, Any]) -> None:
    _ADS_OVERVIEW_CACHE[key] = (_time.time(), result)
    if len(_ADS_OVERVIEW_CACHE) <= _ADS_OVERVIEW_CACHE_MAX_SIZE:
        return
    now = _time.time()
    for k, (created_at, _) in list(_ADS_OVERVIEW_CACHE.items()):
        if now - created_at >= _ADS_OVERVIEW_CACHE_TTL_SECONDS:
            _ADS_OVERVIEW_CACHE.pop(k, None)
    overflow = len(_ADS_OVERVIEW_CACHE) - _ADS_OVERVIEW_CACHE_MAX_SIZE
    if overflow > 0:
        oldest = sorted(_ADS_OVERVIEW_CACHE.items(), key=lambda item: item[1][0])[:overflow]
        for k, _ in oldest:
            _ADS_OVERVIEW_CACHE.pop(k, None)





JP_GROUPS = ["演示人员005", "演示人员046", "演示人员015"]
PH_GROUPS = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH"]
PH_REPORTING_GROUPS = [*PH_GROUPS, "数字化"]





def _to_float(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _positive_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        value = float(v)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _to_int(v: Any) -> int:
    return int(_to_float(v))


def _safe_div(a: Any, x: Any) -> float:
    """routes.js safe(a,x):x>0 ? a/x : 0。"""
    a, x = _to_float(a), _to_float(x)
    return (a / x) if x > 0 else 0.0


def _fmt_d(d: datetime) -> str:
    return d.strftime("%Y-%m-%d")


def _ads_team_filter(group: str, params: Dict[str, Any], team: Optional[str], prefix: str) -> str:
    """See the collaboration README for environment and data scope."""
    if team and isinstance(team, str) and team != "all" and team.strip():
        params[f"{prefix}_team"] = team.strip()
        return f" AND s.Marketing_Team = :{prefix}_team"
    if group == "jp":
        return ' AND ' + reporting_team_condition('jp', 's.Marketing_Team', 's.sid', params, f'{prefix}jp', JP_GROUPS)
    if group == "ph":
        return ' AND ' + reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, f'{prefix}ph', PH_REPORTING_GROUPS)
    return ""


def _parse_ads_date_range(start: Optional[str], end: Optional[str]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    import re
    rgx = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    yest = today - timedelta(days=1)

    s = datetime.strptime(start, "%Y-%m-%d") if (start and rgx.match(start)) else None
    e = datetime.strptime(end, "%Y-%m-%d") if (end and rgx.match(end)) else None
    if s is None and e is None:
        s = yest
        e = yest
    elif s is not None and e is None:
        e = s
    elif s is None and e is not None:
        s = e
    if s > e:
        s, e = e, s
    
    if e > yest:
        e = yest
    if s > e:
        s = e
    days = round((e - s).total_seconds() / 86400.0) + 1
    base_end = s - timedelta(days=1)
    base_start = base_end - timedelta(days=(days - 1))
    return {
        "start": _fmt_d(s),
        "end": _fmt_d(e),
        "days": days,
        "baseStart": _fmt_d(base_start),
        "baseEnd": _fmt_d(base_end),
    }


def _month_shift(month_start: datetime, months: int) -> datetime:
    idx = month_start.year * 12 + month_start.month - 1 + months
    return datetime(idx // 12, idx % 12 + 1, 1)


def _ads_trend_buckets(mode: str, end_dt: datetime) -> Dict[str, Any]:
    if mode == "week":
        week_start = end_dt - timedelta(days=end_dt.weekday())
        start_dt = week_start - timedelta(days=21)
        buckets = []
        for i in range(4):
            bucket_start = start_dt + timedelta(days=i * 7)
            bucket_end = min(bucket_start + timedelta(days=6), end_dt)
            buckets.append({
                "key": _fmt_d(bucket_start),
                "label": bucket_start.strftime("%m/%d") + "-" + bucket_end.strftime("%m/%d"),
            })
        return {"start": _fmt_d(start_dt), "buckets": buckets}
    if mode == "month":
        current_month = datetime(end_dt.year, end_dt.month, 1)
        start_dt = _month_shift(current_month, -3)
        buckets = []
        for i in range(4):
            bucket_month = _month_shift(start_dt, i)
            buckets.append({
                "key": bucket_month.strftime("%Y-%m"),
                "label": bucket_month.strftime("%m月"),
            })
        return {"start": _fmt_d(start_dt), "buckets": buckets}

    start_dt = end_dt - timedelta(days=6)
    buckets = []
    for i in range(7):
        day = start_dt + timedelta(days=i)
        buckets.append({"key": _fmt_d(day), "label": day.strftime("%m-%d")})
    return {"start": _fmt_d(start_dt), "buckets": buckets}


def _resolve_shopname_scope(current_user: User, db: Session, conn) -> Optional[List[str]]:
    """store-scope → 可见 Shop_Name 列表(供无 sid 列的表用 shop_name IN 收窄)。

    None = admin(不限制);[] = 普通员工无可见店铺(调用方短路返回空);list = 限制。
    实现:_resolve_sid_filter 拿可见 sid → 反查 amz_shop_list.Shop_Name。
    """
    sid_filter = _resolve_sid_filter(current_user, db, conn)
    if sid_filter is None:
        return None
    if not sid_filter:
        return []
    sp: Dict[str, Any] = {}
    ph = _in_clause(sid_filter, sp, "sid")
    rows = conn.execute(text(f"""
        SELECT DISTINCT Shop_Name FROM amz_shop_list
        WHERE Shop_Name IS NOT NULL AND Shop_Name != '' AND sid IN ({ph})
    """), sp).mappings().all()
    names = [r["Shop_Name"] for r in rows if r["Shop_Name"]]
    return names  


def _shopname_scope_clause(
    name_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str,
    prefix: str = "scope",
) -> str:
    """返回 ' AND r.shop_name IN (:scope0,...)' 并写入 params。

    None → ''(admin);[] → ' AND 1=0'(无可见 shop_name,防御)。
    """
    if name_filter is None:
        return ""
    if not name_filter:
        return " AND 1=0"
    ph = ",".join([f":{prefix}{i}" for i in range(len(name_filter))])
    for i, v in enumerate(name_filter):
        params[f"{prefix}{i}"] = v
    return f" AND {col} IN ({ph})"


def _selected_shop_clause(shop: Optional[str], params: Dict[str, Any], col: str, prefix: str) -> str:
    """Optional selected shop filter from the legacy page dropdown."""
    if not shop or shop == "all":
        return ""
    params[f"{prefix}_shop"] = shop
    return f" AND {col} = :{prefix}_shop"







@router.get("/ads-overview/teams")
def ads_overview_teams(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"teams": []}

        params: Dict[str, Any] = {}
        scope = _sid_in_clause(sid_filter, params, "sid", "scope")
        rows = conn.execute(text(f"""
            SELECT Marketing_Team AS team, COUNT(*) AS shop_count
            FROM amz_shop_list
            WHERE Marketing_Team IS NOT NULL AND Marketing_Team <> ''
              AND Marketing_Team <> '迈为'
              {scope}
            GROUP BY Marketing_Team
            ORDER BY shop_count DESC
        """), params).mappings().all()

        jp_set, ph_set = set(JP_GROUPS), set(PH_REPORTING_GROUPS)
        teams = [{
            "team": r["team"],
            "shop_count": _to_int(r["shop_count"]),
            "bucket": "jp" if r["team"] in jp_set else ("ph" if r["team"] in ph_set else "other"),
        } for r in rows]
        return {"teams": teams}


@router.get("/ads-overview/shop-options")
def ads_overview_shop_options(
    group: str = "all",
    team: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    refresh: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    date_range = _parse_ads_date_range(start, end)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        cache_key = _ads_cache_key(
            "shop-options", current_user, _cache_scope_value(sid_filter),
            group=group, team=team, start=date_range["start"], end=date_range["end"],
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        if sid_filter == []:
            result = {"range": {"start": date_range["start"], "end": date_range["end"], "days": date_range["days"]}, "shops": []}
            _cache_set(cache_key, result)
            return result

        params: Dict[str, Any] = {"start": date_range["start"], "end": date_range["end"]}
        team_sql = _ads_team_filter(group, params, team, "opt")
        scope_sql = _sid_in_clause(sid_filter, params, "s.sid", "scope")
        rows = conn.execute(text(f"""
            SELECT
                d.shop_name,
                s.Marketing_Team AS team,
                s.Merchandising AS merchandising,
                COALESCE(SUM(d.cost), 0) AS cost
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            WHERE d.report_date >= :start AND d.report_date <= :end
              AND d.entity_level = '商品广告'
              {team_sql}
              {scope_sql}
            GROUP BY d.shop_name, s.Marketing_Team, s.Merchandising
            ORDER BY cost DESC, d.shop_name
        """), params).mappings().all()
        result = {
            "range": {"start": date_range["start"], "end": date_range["end"], "days": date_range["days"]},
            "shops": [{
                "shop_name": r["shop_name"],
                "team": r["team"],
                "merchandising": r["merchandising"],
                "cost": _to_float(r["cost"]),
            } for r in rows],
        }
        _cache_set(cache_key, result)
        return result







@router.get("/ads-overview/summary")
def ads_overview_summary(
    group: str = "all",
    team: Optional[str] = None,
    shop: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    refresh: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rng = _parse_ads_date_range(start, end)

    def _empty_agg() -> Dict[str, Any]:
        return {
            "cost": 0.0, "sales": 0.0, "orders": 0, "impressions": 0, "clicks": 0,
            "revenue": 0.0, "profit": 0.0, "adsShopCount": 0, "marginShopCount": 0,
        }

    def _kpi(agg: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "cost": agg["cost"],
            "sales": agg["sales"],
            "orders": agg["orders"],
            "impressions": agg["impressions"],
            "clicks": agg["clicks"],
            "revenue": agg["revenue"],
            "profit": agg["profit"],
            "acos": _safe_div(agg["cost"], agg["sales"]) * 100,
            "tcos": _safe_div(agg["cost"], agg["revenue"]) * 100,
            "ctr": _safe_div(agg["clicks"], agg["impressions"]) * 100,
            "cvr": _safe_div(agg["orders"], agg["clicks"]) * 100,
            "cpc": _safe_div(agg["cost"], agg["clicks"]),
            "adsShopCount": agg["adsShopCount"],
            "marginShopCount": agg["marginShopCount"],
        }

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        cache_key = _ads_cache_key(
            "summary", current_user, _cache_scope_value(sid_filter),
            group=group, team=team, shop=shop,
            start=rng["start"], end=rng["end"],
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        if sid_filter == []:
            y = _empty_agg()
            b = _empty_agg()
        else:
            def aggregate_range(start_date: str, end_date: str) -> Dict[str, Any]:
                
                ads_params: Dict[str, Any] = {"sd": start_date, "ed": end_date}
                ads_tf = _ads_team_filter(group, ads_params, team, "ads")
                ads_scope = _sid_in_clause(sid_filter, ads_params, "s.sid", "adsscope")
                ads_shop = _selected_shop_clause(shop, ads_params, "d.shop_name", "adssel")
                ads_row = conn.execute(text(f"""
                    SELECT
                        COALESCE(SUM(d.cost  * COALESCE(er.rate_to_usd, 1)), 0) AS cost_usd,
                        COALESCE(SUM(d.sales * COALESCE(er.rate_to_usd, 1)), 0) AS sales_usd,
                        COALESCE(SUM(d.orders), 0)      AS orders,
                        COALESCE(SUM(d.impressions), 0) AS impressions,
                        COALESCE(SUM(d.clicks), 0)      AS clicks,
                        COUNT(DISTINCT d.shop_name)     AS ads_shop_count
                    FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
                    JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
                    LEFT JOIN monthly_exchange_rate er
                        ON er.currency_code = COALESCE(s.Currency, 'USD')
                       AND er.year  = YEAR(d.report_date)
                       AND er.month = MONTH(d.report_date)
                    WHERE d.report_date >= :sd AND d.report_date <= :ed
                      AND d.entity_level = '商品广告'{ads_tf}{ads_scope}{ads_shop}
                """), ads_params).mappings().first()

                
                m_params: Dict[str, Any] = {"sd": start_date, "ed": end_date}
                m_tf = _ads_team_filter(group, m_params, team, "mar")
                m_scope = _sid_in_clause(sid_filter, m_params, "s.sid", "marscope")
                m_shop = _selected_shop_clause(shop, m_params, "m.shop", "marsel")
                mar_row = conn.execute(text(f"""
                    SELECT
                        COALESCE(SUM(m.amount       * COALESCE(er.rate_to_usd, 1)), 0) AS revenue_usd,
                        COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd,
                        COUNT(DISTINCT m.shop)                                          AS margin_shop_count
                    FROM margin m
                    JOIN amz_shop_list s ON s.Shop_Name = m.shop
                    LEFT JOIN monthly_exchange_rate er
                        ON er.currency_code = COALESCE(m.Currency, s.Currency, 'USD')
                       AND er.year  = YEAR(m.datetime)
                       AND er.month = MONTH(m.datetime)
                    WHERE m.datetime >= :sd AND m.datetime <= :ed{m_tf}{m_scope}{m_shop}
                """), m_params).mappings().first()

                return {
                    "cost": _to_float(ads_row["cost_usd"]),
                    "sales": _to_float(ads_row["sales_usd"]),
                    "orders": _to_int(ads_row["orders"]),
                    "impressions": _to_int(ads_row["impressions"]),
                    "clicks": _to_int(ads_row["clicks"]),
                    "revenue": _to_float(mar_row["revenue_usd"]),
                    "profit": _to_float(mar_row["profit_usd"]),
                    "adsShopCount": _to_int(ads_row["ads_shop_count"]),
                    "marginShopCount": _to_int(mar_row["margin_shop_count"]),
                }

            y = aggregate_range(rng["start"], rng["end"])
            b = aggregate_range(rng["baseStart"], rng["baseEnd"])

        result = {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
            },
            "group": group,
            "yesterday": _kpi(y),
            "baseline_7d": _kpi(b),
        }
        _cache_set(cache_key, result)
        return result






@router.get("/ads-overview/trend")
def ads_overview_trend(
    group: str = "all",
    team: Optional[str] = None,
    shop: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    mode: str = "day",
    refresh: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    mode_key = mode if mode in {"day", "week", "month"} else "day"
    rng = _parse_ads_date_range(start, end)
    end_dt = datetime.strptime(rng["end"], "%Y-%m-%d")
    bucket_meta = _ads_trend_buckets(mode_key, end_dt)
    trend_start = bucket_meta["start"]
    trend_end = rng["end"]
    trend_end_next = _fmt_d(end_dt + timedelta(days=1))

    points_by_key: Dict[str, Dict[str, Any]] = {}
    for bucket in bucket_meta["buckets"]:
        points_by_key[bucket["key"]] = {
            "key": bucket["key"],
            "label": bucket["label"],
            "cost": 0.0,
            "sales": 0.0,
            "orders": 0,
            "impressions": 0,
            "clicks": 0,
            "revenue": 0.0,
            "profit": 0.0,
            "acos": 0.0,
            "tacos": 0.0,
        }

    if mode_key == "week":
        ads_bucket_expr = "DATE_FORMAT(DATE_SUB(DATE(d.report_date), INTERVAL WEEKDAY(d.report_date) DAY), '%Y-%m-%d')"
        margin_bucket_expr = "DATE_FORMAT(DATE_SUB(DATE(m.datetime), INTERVAL WEEKDAY(m.datetime) DAY), '%Y-%m-%d')"
        ads_bucket_meta = "MIN(YEARWEEK(d.report_date, 1)) AS year_week,"
    elif mode_key == "month":
        ads_bucket_expr = "DATE_FORMAT(d.report_date, '%Y-%m')"
        margin_bucket_expr = "DATE_FORMAT(m.datetime, '%Y-%m')"
        ads_bucket_meta = "NULL AS year_week,"
    else:
        ads_bucket_expr = "DATE_FORMAT(d.report_date, '%Y-%m-%d')"
        margin_bucket_expr = "DATE_FORMAT(m.datetime, '%Y-%m-%d')"
        ads_bucket_meta = "NULL AS year_week,"

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        cache_key = _ads_cache_key(
            "trend", current_user, _cache_scope_value(sid_filter),
            group=group, team=team, shop=shop,
            start=trend_start, end=trend_end, mode=mode_key,
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        if sid_filter != []:
            ads_params: Dict[str, Any] = {"sd": trend_start, "ed": trend_end}
            ads_tf = _ads_team_filter(group, ads_params, team, "trendads")
            ads_scope = _sid_in_clause(sid_filter, ads_params, "s.sid", "trendadsscope")
            ads_shop = _selected_shop_clause(shop, ads_params, "d.shop_name", "trendadssel")
            ads_rows = conn.execute(text(f"""
                SELECT
                    {ads_bucket_expr} AS bucket,
                    {ads_bucket_meta}
                    COALESCE(SUM(d.cost  * COALESCE(er.rate_to_usd, 1)), 0) AS cost_usd,
                    COALESCE(SUM(d.sales * COALESCE(er.rate_to_usd, 1)), 0) AS sales_usd,
                    COALESCE(SUM(d.orders), 0)      AS orders,
                    COALESCE(SUM(d.impressions), 0) AS impressions,
                    COALESCE(SUM(d.clicks), 0)      AS clicks
                FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
                JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
                LEFT JOIN monthly_exchange_rate er
                    ON er.currency_code = COALESCE(s.Currency, 'USD')
                   AND er.year  = YEAR(d.report_date)
                   AND er.month = MONTH(d.report_date)
                WHERE d.report_date >= :sd AND d.report_date <= :ed
                  AND d.entity_level = '商品广告'{ads_tf}{ads_scope}{ads_shop}
                GROUP BY bucket
                ORDER BY MIN(d.report_date)
            """), ads_params).mappings().all()

            margin_params: Dict[str, Any] = {
                "sd": trend_start,
                "ed_next": trend_end_next,
            }
            margin_tf = _ads_team_filter(group, margin_params, team, "trendmar")
            margin_scope = _sid_in_clause(sid_filter, margin_params, "s.sid", "trendmarscope")
            margin_shop = _selected_shop_clause(shop, margin_params, "m.shop", "trendmarsel")
            margin_rows = conn.execute(text(f"""
                SELECT
                    {margin_bucket_expr} AS bucket,
                    COALESCE(SUM(m.amount       * COALESCE(er.rate_to_usd, 1)), 0) AS revenue_usd,
                    COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd
                FROM margin m
                JOIN amz_shop_list s ON s.Shop_Name = m.shop
                LEFT JOIN monthly_exchange_rate er
                    ON er.currency_code = COALESCE(m.Currency, s.Currency, 'USD')
                   AND er.year  = YEAR(m.datetime)
                   AND er.month = MONTH(m.datetime)
                WHERE m.datetime >= :sd AND m.datetime < :ed_next{margin_tf}{margin_scope}{margin_shop}
                GROUP BY bucket
                ORDER BY MIN(m.datetime)
            """), margin_params).mappings().all()

            for row in ads_rows:
                point = points_by_key.get(str(row["bucket"]))
                if not point:
                    continue
                point["cost"] = _to_float(row["cost_usd"])
                point["sales"] = _to_float(row["sales_usd"])
                point["orders"] = _to_int(row["orders"])
                point["impressions"] = _to_int(row["impressions"])
                point["clicks"] = _to_int(row["clicks"])

            for row in margin_rows:
                point = points_by_key.get(str(row["bucket"]))
                if not point:
                    continue
                point["revenue"] = _to_float(row["revenue_usd"])
                point["profit"] = _to_float(row["profit_usd"])

        for point in points_by_key.values():
            point["acos"] = _safe_div(point["cost"], point["sales"]) * 100
            point["tacos"] = _safe_div(point["cost"], point["revenue"]) * 100

        result = {
            "date": trend_end,
            "range": {
                "start": trend_start,
                "end": trend_end,
                "mode": mode_key,
                "selectedStart": rng["start"],
                "selectedEnd": rng["end"],
            },
            "group": group,
            "mode": mode_key,
            "points": list(points_by_key.values()),
        }
        _cache_set(cache_key, result)
        return result







@router.get("/ads-overview/shops")
@cached_endpoint(ttl=600)
def ads_overview_shops(
    group: str = "all",
    team: Optional[str] = None,
    shop: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rng = _parse_ads_date_range(start, end)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "date": rng["end"],
                "range": {
                    "start": rng["start"], "end": rng["end"], "days": rng["days"],
                    "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
                },
                "group": group,
                "shops": [],
            }

        
        p1: Dict[str, Any] = {"sd": rng["start"], "ed": rng["end"]}
        tf1 = _ads_team_filter(group, p1, team, "a")
        sc1 = _sid_in_clause(sid_filter, p1, "s.sid", "ascope")
        sel1 = _selected_shop_clause(shop, p1, "d.shop_name", "asel")
        rows = conn.execute(text(f"""
            SELECT
                d.shop_name,
                s.Marketing_Team AS team,
                s.Merchandising AS merchandising,
                s.Currency AS currency,
                COALESCE(SUM(d.cost),0) AS cost,
                COALESCE(SUM(d.sales),0) AS sales,
                COALESCE(SUM(d.orders),0) AS orders,
                COALESCE(SUM(d.impressions),0) AS impressions,
                COALESCE(SUM(d.clicks),0) AS clicks
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            WHERE d.report_date >= :sd AND d.report_date <= :ed
              AND d.entity_level = '商品广告'{tf1}{sc1}{sel1}
            GROUP BY d.shop_name, s.Marketing_Team, s.Merchandising, s.Currency
        """), p1).mappings().all()

        
        spark_end = rng["end"]
        spark_start_dt = datetime.strptime(rng["end"], "%Y-%m-%d") - timedelta(days=6)
        spark_start = _fmt_d(spark_start_dt)
        p2: Dict[str, Any] = {"sd": spark_start, "ed": spark_end}
        tf2 = _ads_team_filter(group, p2, team, "b")
        sc2 = _sid_in_clause(sid_filter, p2, "s.sid", "bscope")
        sel2 = _selected_shop_clause(shop, p2, "d.shop_name", "bsel")
        trend = conn.execute(text(f"""
            SELECT d.shop_name, d.report_date, SUM(d.cost) cost
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            WHERE d.report_date >= :sd AND d.report_date <= :ed
              AND d.entity_level = '商品广告'{tf2}{sc2}{sel2}
            GROUP BY d.shop_name, d.report_date
            ORDER BY d.shop_name, d.report_date
        """), p2).mappings().all()

        
        p3: Dict[str, Any] = {"sd": rng["start"], "ed": rng["end"]}
        tf3 = _ads_team_filter(group, p3, team, "c")
        sc3 = _sid_in_clause(sid_filter, p3, "s.sid", "cscope")
        sel3 = _selected_shop_clause(shop, p3, "m.shop", "csel")
        profit = conn.execute(text(f"""
            SELECT m.shop AS shop_name,
                   SUM(m.Gross_profit) AS profit,
                   SUM(m.amount) AS revenue,
                   SUM(m.volume) AS units
            FROM margin m
            JOIN amz_shop_list s ON s.Shop_Name = m.shop
            WHERE m.datetime >= :sd AND m.datetime <= :ed{tf3}{sc3}{sel3}
            GROUP BY m.shop
        """), p3).mappings().all()

        
        trend_map: Dict[str, List[float]] = {}
        for r in trend:
            trend_map.setdefault(r["shop_name"], []).append(_to_float(r["cost"]))

        
        profit_map: Dict[str, Dict[str, float]] = {}
        for r in profit:
            profit_map[r["shop_name"]] = {
                "profit": _to_float(r["profit"]),
                "revenue": _to_float(r["revenue"]),
                "units": _to_float(r["units"]),
            }

        
        currency_missing = [r["shop_name"] for r in rows if not r["currency"]]
        currency_map: Dict[str, str] = {}
        if currency_missing:
            cp: Dict[str, Any] = {}
            ph = _in_clause(currency_missing, cp, "cm")
            cur = conn.execute(text(f"""
                SELECT shop, Currency FROM margin WHERE shop IN ({ph}) GROUP BY shop, Currency
            """), cp).mappings().all()
            for c in cur:
                currency_map[c["shop"]] = c["Currency"]

        result = []
        for r in rows:
            cost = _to_float(r["cost"])
            sales = _to_float(r["sales"])
            p = profit_map.get(r["shop_name"], {"profit": 0.0, "revenue": 0.0, "units": 0.0})
            result.append({
                "shop_name": r["shop_name"],
                "team": r["team"],
                "merchandising": r["merchandising"],
                "currency": r["currency"] or currency_map.get(r["shop_name"], "") or "",
                "cost": cost,
                "sales": sales,
                "orders": _to_int(r["orders"]),
                "impressions": _to_int(r["impressions"]),
                "clicks": _to_int(r["clicks"]),
                "acos": _safe_div(cost, sales) * 100,
                "ctr": _safe_div(r["clicks"], r["impressions"]) * 100,
                "cvr": _safe_div(r["orders"], r["clicks"]) * 100,
                "cpc": _safe_div(cost, r["clicks"]),
                "profit": p["profit"],
                "revenue": p["revenue"],
                "units": p["units"],
                "tcos": (cost / p["revenue"] * 100) if p["revenue"] > 0 else 0,
                "acoas": (cost / p["revenue"] * 100) if p["revenue"] > 0 else 0,
                "cost_trend_7d": trend_map.get(r["shop_name"], []),
            })
        
        result.sort(key=lambda x: x["cost"], reverse=True)

        return {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
            },
            "group": group,
            "shops": result,
        }






@router.get("/ads-overview/products")
def ads_overview_products(
    group: str = "ph",
    team: Optional[str] = None,
    shop: Optional[str] = None,
    merchandising: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    refresh: Optional[str] = None,
    limit: int = Query(120, ge=1, le=300),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rng = _parse_ads_date_range(start, end)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        cache_key = _ads_cache_key(
            "products", current_user, _cache_scope_value(sid_filter),
            group=group, team=team, shop=shop, merchandising=merchandising,
            start=rng["start"], end=rng["end"], limit=limit,
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        if sid_filter == []:
            result = {
                "date": rng["end"],
                "range": {
                    "start": rng["start"], "end": rng["end"], "days": rng["days"],
                    "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
                },
                "group": group,
                "products": [],
            }
            _cache_set(cache_key, result)
            return result

        params: Dict[str, Any] = {"sd": rng["start"], "ed": rng["end"], "lim": limit, "entity": "商品广告"}
        _bind_inactive_ads_state_params(params)
        team_sql = _ads_team_filter(group, params, team, "p")
        scope_sql = _sid_in_clause(sid_filter, params, "s.sid", "pscope")
        shop_sql = _selected_shop_clause(shop, params, "d.shop_name", "psel")
        merchandising_sql = ""
        if merchandising and merchandising != "all" and str(merchandising).strip():
            params["p_merchandising"] = str(merchandising).strip()
            merchandising_sql = """
              AND COALESCE(
                (
                  SELECT NULLIF(TRIM(gs.merchandising), '')
                  FROM puhuo_listing_grade_snapshot gs
                  WHERE gs.snapshot_date = (SELECT MAX(snapshot_date) FROM puhuo_listing_grade_snapshot)
                    AND gs.shop_name = d.shop_name
                    AND (
                      (d.asin_info IS NOT NULL AND d.asin_info <> '' AND gs.asin = d.asin_info)
                      OR (
                        d.sku IS NOT NULL AND d.sku <> ''
                        AND (gs.local_sku = d.sku OR gs.seller_sku = d.sku)
                      )
                    )
                  ORDER BY gs.id DESC
                  LIMIT 1
                ),
                NULLIF(TRIM(s.Merchandising), '')
              ) = :p_merchandising
            """
        active_state_sql = _active_ads_state_sql("d")
        active_sp_ad_sql = _active_ads_state_sql("gg", ("state", "serving_status"))
        base_rows = conn.execute(text(f"""
            SELECT
                d.shop_name,
                s.sid,
                s.Marketing_Team AS team,
                s.Merchandising AS merchandising,
                s.Currency AS currency,
                COALESCE(NULLIF(d.asin_info, ''), '') AS asin,
                COALESCE(NULLIF(d.sku, ''), '') AS ad_sku,
                COALESCE(SUM(d.cost), 0) AS cost,
                COALESCE(SUM(d.sales), 0) AS sales,
                COALESCE(SUM(d.orders), 0) AS orders,
                COALESCE(SUM(d.impressions), 0) AS impressions,
                COALESCE(SUM(d.clicks), 0) AS clicks,
                COALESCE(SUM(d.units), 0) AS units,
                COUNT(DISTINCT NULLIF(d.campaign_id, '')) AS campaigns,
                MAX(d.report_date) AS last_report_date
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            LEFT JOIN sp_gg gg ON gg.ad_id = d.ad_id
            WHERE d.report_date >= :sd AND d.report_date <= :ed
              AND d.entity_level = :entity
              AND {active_state_sql}
              AND (gg.ad_id IS NULL OR ({active_sp_ad_sql}))
              {team_sql}
              {merchandising_sql}
              {scope_sql}
              {shop_sql}
            GROUP BY
                d.shop_name, s.sid, s.Marketing_Team, s.Merchandising, s.Currency,
                COALESCE(NULLIF(d.asin_info, ''), ''),
                COALESCE(NULLIF(d.sku, ''), '')
            HAVING (cost > 0 OR sales > 0 OR orders > 0 OR clicks > 0)
               AND MAX(d.report_date) >= DATE_SUB(:ed, INTERVAL 2 DAY)
            ORDER BY cost DESC, sales DESC
            LIMIT :lim
        """), params).mappings().all()

        def uniq(values: List[Any]) -> List[Any]:
            seen = set()
            out = []
            for value in values:
                text_value = str(value or "").strip()
                if text_value and text_value not in seen:
                    seen.add(text_value)
                    out.append(value)
            return out

        sids = uniq([r["sid"] for r in base_rows])
        shops = uniq([r["shop_name"] for r in base_rows])
        asins = uniq([r["asin"] for r in base_rows])
        ad_skus = uniq([r["ad_sku"] for r in base_rows])

        listing_by_asin: Dict[tuple, Any] = {}
        listing_by_seller_sku: Dict[tuple, Any] = {}
        listing_by_local_sku: Dict[tuple, Any] = {}
        if sids and (asins or ad_skus):
            listing_params: Dict[str, Any] = {}
            sid_ph = _in_clause(sids, listing_params, "lsid")
            listing_filters = []
            if asins:
                listing_filters.append(f"asin IN ({_in_clause(asins, listing_params, 'lasin')})")
            if ad_skus:
                listing_filters.append(f"seller_sku IN ({_in_clause(ad_skus, listing_params, 'lssku')})")
                listing_filters.append(f"local_sku IN ({_in_clause(ad_skus, listing_params, 'llsku')})")
            listing_rows = conn.execute(text(f"""
                SELECT sid, asin, seller_sku, local_sku, local_name, item_name, small_image_url, level
                FROM listing
                WHERE sid IN ({sid_ph}) AND ({' OR '.join(listing_filters)})
            """), listing_params).mappings().all()
            for row in listing_rows:
                sid = str(row.get("sid") or "")
                if row.get("asin"):
                    listing_by_asin.setdefault((sid, str(row["asin"])), row)
                if row.get("seller_sku"):
                    listing_by_seller_sku.setdefault((sid, str(row["seller_sku"])), row)
                if row.get("local_sku"):
                    listing_by_local_sku.setdefault((sid, str(row["local_sku"])), row)

        grade_by_asin: Dict[tuple, Any] = {}
        grade_by_seller_sku: Dict[tuple, Any] = {}
        grade_by_local_sku: Dict[tuple, Any] = {}
        if shops and (asins or ad_skus):
            grade_params: Dict[str, Any] = {}
            shop_ph = _in_clause(shops, grade_params, "gshop")
            grade_filters = []
            if asins:
                grade_filters.append(f"asin IN ({_in_clause(asins, grade_params, 'gasin')})")
            if ad_skus:
                grade_filters.append(f"seller_sku IN ({_in_clause(ad_skus, grade_params, 'gssku')})")
                grade_filters.append(f"local_sku IN ({_in_clause(ad_skus, grade_params, 'glsku')})")
            grade_rows = conn.execute(text(f"""
                SELECT shop_name, asin, local_sku, seller_sku, grade, commercial_grade_reason,
                       sales_30d_units, sales_90d_per_day, gross_margin_pct
                FROM puhuo_listing_grade_snapshot
                WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM puhuo_listing_grade_snapshot)
                  AND shop_name IN ({shop_ph})
                  AND ({' OR '.join(grade_filters)})
            """), grade_params).mappings().all()
            for row in grade_rows:
                shop_name = str(row.get("shop_name") or "")
                if row.get("asin"):
                    grade_by_asin.setdefault((shop_name, str(row["asin"])), row)
                if row.get("seller_sku"):
                    grade_by_seller_sku.setdefault((shop_name, str(row["seller_sku"])), row)
                if row.get("local_sku"):
                    grade_by_local_sku.setdefault((shop_name, str(row["local_sku"])), row)

        bid_by_asin: Dict[tuple, Any] = {}
        if shops and asins:
            bid_params: Dict[str, Any] = {}
            bid_shop_ph = _in_clause(shops, bid_params, "bshop")
            bid_asin_ph = _in_clause(asins, bid_params, "basin")
            bid_rows = conn.execute(text(f"""
                SELECT snapshot_date, shop_name, asin, business_tier, risk_status,
                       reason_codes, current_bid, effective_bid, configured_bid,
                       final_bid, safe_bid_cap, price, avg_sale_price_d30,
                       actual_cpc_d30, cpc_price_ratio, currency
                FROM ad_bid_tier_snapshot_v2
                WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM ad_bid_tier_snapshot_v2)
                  AND shop_name IN ({bid_shop_ph})
                  AND asin IN ({bid_asin_ph})
            """), bid_params).mappings().all()
            for row in bid_rows:
                shop_name = str(row.get("shop_name") or "")
                asin = str(row.get("asin") or "")
                if shop_name and asin:
                    bid_by_asin.setdefault((shop_name, asin), row)

        suggestion_bid_by_asin: Dict[tuple, Any] = {}
        if shops and asins:
            sug_params: Dict[str, Any] = {}
            sug_shop_ph = _in_clause(shops, sug_params, "sugshop")
            sug_asin_ph = _in_clause(asins, sug_params, "sugasin")
            sug_rows = conn.execute(text(f"""
                SELECT shop_name, asin, current_bid, suggested_bid, modified_bid,
                       target_acos, logic_desc, created_at
                FROM bid_suggestions
                WHERE shop_name IN ({sug_shop_ph})
                  AND asin IN ({sug_asin_ph})
                  AND (current_bid IS NOT NULL OR suggested_bid IS NOT NULL OR modified_bid IS NOT NULL)
                ORDER BY created_at DESC, id DESC
            """), sug_params).mappings().all()
            for row in sug_rows:
                shop_name = str(row.get("shop_name") or "")
                asin = str(row.get("asin") or "")
                if shop_name and asin:
                    suggestion_bid_by_asin.setdefault((shop_name, asin), row)

        products = []
        for r in base_rows:
            asin = str(r.get("asin") or "")
            ad_sku = str(r.get("ad_sku") or "")
            sid = str(r.get("sid") or "")
            shop_name = str(r.get("shop_name") or "")
            listing_row = (
                listing_by_asin.get((sid, asin))
                or listing_by_seller_sku.get((sid, ad_sku))
                or listing_by_local_sku.get((sid, ad_sku))
                or {}
            )
            grade_row = (
                grade_by_asin.get((shop_name, asin))
                or grade_by_seller_sku.get((shop_name, ad_sku))
                or grade_by_local_sku.get((shop_name, ad_sku))
                or {}
            )
            bid_row = bid_by_asin.get((shop_name, asin)) or {}
            suggestion_bid_row = suggestion_bid_by_asin.get((shop_name, asin)) or {}
            current_bid = None
            current_bid_source = None
            current_bid_created_at = None
            for field, label in (
                ("current_bid", "current_bid"),
                ("effective_bid", "effective_bid"),
                ("configured_bid", "configured_bid"),
                ("final_bid", "final_bid"),
            ):
                value = _positive_float(bid_row.get(field))
                if value is not None:
                    current_bid = value
                    current_bid_source = label
                    break
            if current_bid is None:
                suggestion_bid = _positive_float(suggestion_bid_row.get("current_bid"))
                if suggestion_bid is not None:
                    current_bid = suggestion_bid
                    current_bid_source = "bid_suggestions.current_bid"
                    current_bid_created_at = str(suggestion_bid_row.get("created_at")) if suggestion_bid_row.get("created_at") else None
            local_sku = str(grade_row.get("local_sku") or listing_row.get("local_sku") or "")
            seller_sku = str(grade_row.get("seller_sku") or listing_row.get("seller_sku") or "")
            sku = local_sku or seller_sku or ad_sku
            cost = _to_float(r["cost"])
            sales = _to_float(r["sales"])
            clicks = _to_int(r["clicks"])
            impressions = _to_int(r["impressions"])
            orders = _to_int(r["orders"])
            fallback_name = sku or (f"{asin[:3]}****{asin[-3:]}" if len(asin) > 6 else asin) or "未命名商品"
            products.append({
                "shop_name": shop_name,
                "team": r["team"],
                "merchandising": r["merchandising"],
                "currency": r["currency"] or "",
                "sku": sku,
                "local_sku": local_sku or None,
                "seller_sku": seller_sku or None,
                "ad_sku": ad_sku or None,
                "asin": asin or None,
                "asin_masked": f"{asin[:3]}****{asin[-3:]}" if len(asin) > 6 else "****",
                "product_name": listing_row.get("local_name") or listing_row.get("item_name") or fallback_name,
                "image_url": listing_row.get("small_image_url") or "",
                "product_grade": grade_row.get("grade") or listing_row.get("level") or None,
                "product_grade_reason": grade_row.get("commercial_grade_reason") or None,
                "grade_sales_30d_units": None if grade_row.get("sales_30d_units") is None else _to_float(grade_row["sales_30d_units"]),
                "grade_sales_90d_per_day": None if grade_row.get("sales_90d_per_day") is None else _to_float(grade_row["sales_90d_per_day"]),
                "grade_gross_margin_pct": None if grade_row.get("gross_margin_pct") is None else _to_float(grade_row["gross_margin_pct"]),
                "current_bid": current_bid,
                "current_bid_source": current_bid_source,
                "current_bid_snapshot_date": str(bid_row.get("snapshot_date")) if bid_row.get("snapshot_date") else None,
                "current_bid_created_at": current_bid_created_at,
                "safe_bid_cap": _positive_float(bid_row.get("safe_bid_cap")),
                "price": _positive_float(bid_row.get("price")),
                "avg_sale_price_d30": _positive_float(bid_row.get("avg_sale_price_d30")),
                "actual_cpc_d30": _positive_float(bid_row.get("actual_cpc_d30")),
                "cpc_price_ratio": _positive_float(bid_row.get("cpc_price_ratio")),
                "bid_business_tier": bid_row.get("business_tier") or None,
                "bid_risk_status": [x for x in str(bid_row.get("risk_status") or "").split(",") if x],
                "bid_reason_codes": [x for x in str(bid_row.get("reason_codes") or "").split(",") if x],
                "suggested_bid": _positive_float(suggestion_bid_row.get("suggested_bid")),
                "modified_bid": _positive_float(suggestion_bid_row.get("modified_bid")),
                "bid_target_acos": None if suggestion_bid_row.get("target_acos") is None else _to_float(suggestion_bid_row.get("target_acos")),
                "bid_logic_desc": suggestion_bid_row.get("logic_desc") or None,
                "bid_suggestion_created_at": str(suggestion_bid_row.get("created_at")) if suggestion_bid_row.get("created_at") else None,
                "cost": cost,
                "sales": sales,
                "orders": orders,
                "units": _to_int(r["units"]),
                "impressions": impressions,
                "clicks": clicks,
                "campaigns": _to_int(r["campaigns"]),
                "last_report_date": str(r.get("last_report_date")) if r.get("last_report_date") else None,
                "acos": _safe_div(cost, sales) * 100,
                "ctr": _safe_div(clicks, impressions) * 100,
                "cvr": _safe_div(orders, clicks) * 100,
                "cpc": _safe_div(cost, clicks),
                "roas": _safe_div(sales, cost),
            })

        result = {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
            },
            "group": group,
            "products": products,
        }
        _cache_set(cache_key, result)
        return result



def _ads_product_identity_clause(
    alias: str,
    params: Dict[str, Any],
    prefix: str,
    asin: Optional[str],
    sku_values: List[str],
) -> str:
    clean_asin = (asin or "").strip()
    clean_skus = []
    seen = set()
    for value in sku_values:
        text_value = str(value or "").strip()
        if text_value and text_value not in seen:
            seen.add(text_value)
            clean_skus.append(text_value)

    if clean_asin:
        params[f"{prefix}_asin"] = clean_asin
    sku_ph = _in_clause(clean_skus, params, f"{prefix}_sku") if clean_skus else ""

    
    
    asin_expr = f"{alias}.asin_info"
    sku_expr = f"{alias}.sku"
    if clean_asin and clean_skus:
        return f"({asin_expr} = :{prefix}_asin OR {sku_expr} IN ({sku_ph}))"
    if clean_asin:
        return f"{asin_expr} = :{prefix}_asin"
    if clean_skus:
        return f"{sku_expr} IN ({sku_ph})"
    return "1 = 0"


@router.get("/ads-overview/product-detail")
def ads_overview_product_detail(
    group: str = "ph",
    team: Optional[str] = None,
    shop: Optional[str] = None,
    shop_name: Optional[str] = None,
    asin: Optional[str] = None,
    ad_sku: Optional[str] = None,
    seller_sku: Optional[str] = None,
    local_sku: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    refresh: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    rng = _parse_ads_date_range(start, end)
    sku_values = [v for v in (ad_sku, seller_sku, local_sku) if v]

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        cache_key = _ads_cache_key(
            "product-detail", current_user, _cache_scope_value(sid_filter),
            group=group, team=team, shop=shop, shop_name=shop_name,
            asin=asin, ad_sku=ad_sku, seller_sku=seller_sku, local_sku=local_sku,
            start=rng["start"], end=rng["end"],
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        empty_result = {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
            },
            "summary": {},
            "bid_snapshot": {},
            "bid_suggestions": [],
            "campaigns": [],
            "raw_campaigns": [],
        }
        if sid_filter == []:
            _cache_set(cache_key, empty_result)
            return empty_result

        params: Dict[str, Any] = {"sd": rng["start"], "ed": rng["end"], "entity": "商品广告"}
        team_sql = _ads_team_filter(group, params, team, "pd")
        scope_sql = _sid_in_clause(sid_filter, params, "s.sid", "pdscope")
        shop_sql = _selected_shop_clause(shop, params, "d.shop_name", "pdsel")
        if shop_name and shop_name != "all":
            params["detail_shop"] = shop_name
            shop_sql += " AND d.shop_name = :detail_shop"
        product_sql = _ads_product_identity_clause("d", params, "pdprod", asin, sku_values)

        daily_rows = conn.execute(text(f"""
            SELECT
                d.shop_name,
                s.sid,
                MAX(NULLIF(a.ads_profile_id, '')) AS ads_profile_id,
                s.Marketing_Team AS team,
                s.Merchandising AS merchandising,
                s.Currency AS currency,
                COALESCE(NULLIF(d.asin_info, ''), '') AS asin,
                COALESCE(NULLIF(d.sku, ''), '') AS ad_sku,
                COALESCE(NULLIF(d.campaign_id, ''), '') AS campaign_id,
                COALESCE(NULLIF(d.ad_group_id, ''), '') AS ad_group_id,
                COALESCE(NULLIF(d.ad_id, ''), '') AS ad_id,
                MAX(NULLIF(d.campaign_name_info, '')) AS campaign_name,
                MAX(NULLIF(d.ad_group_name_info, '')) AS ad_group_name,
                MAX(NULLIF(d.targeting_type, '')) AS targeting_type,
                MAX(NULLIF(d.match_type, '')) AS match_type,
                MAX(NULLIF(d.keyword_text, '')) AS keyword_text,
                MAX(NULLIF(d.placement, '')) AS placement,
                MAX(NULLIF(d.bidding_strategy, '')) AS bidding_strategy,
                MAX(NULLIF(d.state, '')) AS state,
                MAX(NULLIF(d.campaign_state_info, '')) AS campaign_state,
                MAX(NULLIF(d.ad_group_state_info, '')) AS ad_group_state,
                MAX(d.daily_budget) AS daily_budget,
                MAX(d.ad_group_default_bid) AS ad_group_default_bid,
                MAX(d.bid) AS bid,
                COALESCE(SUM(d.cost), 0) AS cost,
                COALESCE(SUM(d.sales), 0) AS sales,
                COALESCE(SUM(d.orders), 0) AS orders,
                COALESCE(SUM(d.impressions), 0) AS impressions,
                COALESCE(SUM(d.clicks), 0) AS clicks,
                COALESCE(SUM(d.units), 0) AS units,
                MIN(d.report_date) AS first_report_date,
                MAX(d.report_date) AS last_report_date
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            LEFT JOIN ads_shop_auth a ON a.name = d.shop_name
            WHERE d.report_date >= :sd AND d.report_date <= :ed
              AND d.entity_level = :entity
              AND {product_sql}
              {team_sql}
              {scope_sql}
              {shop_sql}
            GROUP BY
                d.shop_name, s.sid, s.Marketing_Team, s.Merchandising, s.Currency,
                COALESCE(NULLIF(d.asin_info, ''), ''),
                COALESCE(NULLIF(d.sku, ''), ''),
                COALESCE(NULLIF(d.campaign_id, ''), ''),
                COALESCE(NULLIF(d.ad_group_id, ''), ''),
                COALESCE(NULLIF(d.ad_id, ''), '')
            HAVING (cost > 0 OR sales > 0 OR orders > 0 OR clicks > 0)
            ORDER BY cost DESC, sales DESC, clicks DESC
            LIMIT 80
        """), params).mappings().all()

        def campaign_out(row: Any) -> Dict[str, Any]:
            cost = _to_float(row.get("cost"))
            sales = _to_float(row.get("sales"))
            clicks = _to_int(row.get("clicks"))
            impressions = _to_int(row.get("impressions"))
            orders = _to_int(row.get("orders"))
            closed_reason = _inactive_ad_state_reason(
                row.get("state"),
                row.get("campaign_state"),
                row.get("ad_group_state"),
            )
            return {
                "shop_name": row.get("shop_name"),
                "sid": row.get("sid"),
                "ads_profile_id": row.get("ads_profile_id") or row.get("profile_id"),
                "currency": row.get("currency") or "",
                "asin": row.get("asin") or None,
                "ad_sku": row.get("ad_sku") or None,
                "campaign_id": row.get("campaign_id") or None,
                "ad_group_id": row.get("ad_group_id") or None,
                "ad_id": row.get("ad_id") or None,
                "campaign_name": row.get("campaign_name") or None,
                "ad_group_name": row.get("ad_group_name") or None,
                "targeting_type": row.get("targeting_type") or None,
                "match_type": row.get("match_type") or None,
                "keyword_text": row.get("keyword_text") or None,
                "placement": row.get("placement") or None,
                "bidding_strategy": row.get("bidding_strategy") or None,
                "state": row.get("state") or None,
                "campaign_state": row.get("campaign_state") or None,
                "ad_group_state": row.get("ad_group_state") or None,
                "serving_status": row.get("serving_status") or None,
                "is_closed": bool(closed_reason),
                "closed_reason": closed_reason,
                "daily_budget": _positive_float(row.get("daily_budget")),
                "ad_group_default_bid": _positive_float(row.get("ad_group_default_bid")),
                "bid": _positive_float(row.get("bid")),
                "cost": cost,
                "sales": sales,
                "orders": orders,
                "units": _to_int(row.get("units")),
                "impressions": impressions,
                "clicks": clicks,
                "acos": _safe_div(cost, sales) * 100,
                "cpc": _safe_div(cost, clicks),
                "ctr": _safe_div(clicks, impressions) * 100,
                "cvr": _safe_div(orders, clicks) * 100,
                "first_report_date": str(row.get("first_report_date")) if row.get("first_report_date") else None,
                "last_report_date": str(row.get("last_report_date")) if row.get("last_report_date") else None,
            }

        campaigns = [campaign_out(row) for row in daily_rows]
        daily_campaign_ids = {str(row.get("campaign_id") or "") for row in daily_rows if row.get("campaign_id")}
        summary = {
            "cost": sum(_to_float(row.get("cost")) for row in daily_rows),
            "sales": sum(_to_float(row.get("sales")) for row in daily_rows),
            "orders": sum(_to_int(row.get("orders")) for row in daily_rows),
            "units": sum(_to_int(row.get("units")) for row in daily_rows),
            "impressions": sum(_to_int(row.get("impressions")) for row in daily_rows),
            "clicks": sum(_to_int(row.get("clicks")) for row in daily_rows),
            "campaigns": len(daily_campaign_ids),
            "last_report_date": max([str(row.get("last_report_date")) for row in daily_rows if row.get("last_report_date")] or [""]),
            "currency": daily_rows[0].get("currency") if daily_rows else "",
        }
        summary["acos"] = _safe_div(summary["cost"], summary["sales"]) * 100
        summary["cpc"] = _safe_div(summary["cost"], summary["clicks"])
        summary["ctr"] = _safe_div(summary["clicks"], summary["impressions"]) * 100
        summary["cvr"] = _safe_div(summary["orders"], summary["clicks"]) * 100

        raw_params: Dict[str, Any] = {"sd": rng["start"], "ed": rng["end"], "entity": "商品广告"}
        raw_team_sql = _ads_team_filter(group, raw_params, team, "pr")
        raw_scope_sql = _sid_in_clause(sid_filter, raw_params, "s.sid", "prscope")
        raw_shop_sql = _selected_shop_clause(shop, raw_params, "r.shop_name", "prsel")
        if shop_name and shop_name != "all":
            raw_params["detail_shop"] = shop_name
            raw_shop_sql += " AND r.shop_name = :detail_shop"
        raw_product_sql = _ads_product_identity_clause("r", raw_params, "prprod", asin, sku_values)
        raw_time = "REPLACE(COALESCE(r.time, ''), ' ', '')"
        raw_start = f"STR_TO_DATE(SUBSTRING_INDEX({raw_time}, '~', 1), '%Y-%m-%d')"
        raw_end = f"STR_TO_DATE(SUBSTRING_INDEX({raw_time}, '~', -1), '%Y-%m-%d')"
        
        
        current_config = sp_storage_v2_enabled()
        raw_period_sql = "" if current_config else (
            f"AND (r.time IS NULL OR r.time = '' OR ({raw_end} >= :sd AND {raw_start} <= :ed))"
        )
        raw_having_sql = "" if current_config else "HAVING (cost > 0 OR sales > 0 OR orders > 0 OR clicks > 0)"
        raw_order_sql = "updated_at DESC" if current_config else "cost DESC, sales DESC, clicks DESC"
        raw_rows = conn.execute(text(f"""
            SELECT
                r.shop_name,
                MAX(s.sid) AS sid,
                MAX(NULLIF(a.ads_profile_id, '')) AS ads_profile_id,
                s.Currency AS currency,
                COALESCE(NULLIF(r.asin_info, ''), '') AS asin,
                COALESCE(NULLIF(r.sku, ''), '') AS ad_sku,
                COALESCE(NULLIF(r.campaign_id, ''), '') AS campaign_id,
                COALESCE(NULLIF(r.ad_group_id, ''), '') AS ad_group_id,
                COALESCE(NULLIF(r.ad_id, ''), '') AS ad_id,
                MAX(COALESCE(NULLIF(r.campaign_name, ''), NULLIF(r.campaign_name_info, ''))) AS campaign_name,
                MAX(COALESCE(NULLIF(r.ad_group_name, ''), NULLIF(r.ad_group_name_info, ''))) AS ad_group_name,
                MAX(NULLIF(r.targeting_type, '')) AS targeting_type,
                MAX(NULLIF(r.match_type, '')) AS match_type,
                MAX(NULLIF(r.keyword_text, '')) AS keyword_text,
                MAX(NULLIF(r.placement, '')) AS placement,
                MAX(NULLIF(r.bidding_strategy, '')) AS bidding_strategy,
                MAX(NULLIF(r.state, '')) AS state,
                MAX(NULLIF(r.campaign_state_info, '')) AS campaign_state,
                MAX(NULLIF(r.ad_group_state_info, '')) AS ad_group_state,
                MAX(r.daily_budget) AS daily_budget,
                MAX(COALESCE(r.ad_group_default_bid, r.ad_group_default_bid_info)) AS ad_group_default_bid,
                MAX(r.bid) AS bid,
                COALESCE(SUM(r.cost), 0) AS cost,
                COALESCE(SUM(r.sales), 0) AS sales,
                COALESCE(SUM(r.orders), 0) AS orders,
                COALESCE(SUM(r.impressions), 0) AS impressions,
                COALESCE(SUM(r.clicks), 0) AS clicks,
                COALESCE(SUM(r.units), 0) AS units,
                GROUP_CONCAT(DISTINCT r.time ORDER BY r.time SEPARATOR ', ') AS report_periods,
                MAX(r.updated_at) AS updated_at
            FROM {sp_config_table()} r
            JOIN amz_shop_list s ON s.Shop_Name = r.shop_name
            LEFT JOIN ads_shop_auth a ON a.name = r.shop_name
            WHERE r.entity_level = :entity
              AND {raw_product_sql}
              {raw_period_sql}
              {raw_team_sql}
              {raw_scope_sql}
              {raw_shop_sql}
            GROUP BY
                r.shop_name, s.Currency,
                COALESCE(NULLIF(r.asin_info, ''), ''),
                COALESCE(NULLIF(r.sku, ''), ''),
                COALESCE(NULLIF(r.campaign_id, ''), ''),
                COALESCE(NULLIF(r.ad_group_id, ''), ''),
                COALESCE(NULLIF(r.ad_id, ''))
            {raw_having_sql}
            ORDER BY {raw_order_sql}
            LIMIT 120
        """), raw_params).mappings().all()
        raw_campaigns = []
        for row in raw_rows:
            item = campaign_out(row)
            item["report_periods"] = row.get("report_periods") or ""
            item["updated_at"] = str(row.get("updated_at")) if row.get("updated_at") else None
            item["included_in_daily"] = bool(item.get("campaign_id") and str(item["campaign_id"]) in daily_campaign_ids)
            raw_campaigns.append(item)

        def campaign_match_keys(item: Dict[str, Any]) -> List[tuple]:
            keys: List[tuple] = []
            campaign_id = str(item.get("campaign_id") or "")
            ad_group_id = str(item.get("ad_group_id") or "")
            ad_id = str(item.get("ad_id") or "")
            if ad_id:
                keys.append(("ad", ad_id))
            if campaign_id and ad_group_id:
                keys.append(("group", campaign_id, ad_group_id))
            if campaign_id:
                keys.append(("campaign", campaign_id))
            return keys

        raw_by_key: Dict[tuple, Dict[str, Any]] = {}
        for raw_item in raw_campaigns:
            for key in campaign_match_keys(raw_item):
                raw_by_key.setdefault(key, raw_item)

        text_fill_fields = (
            "campaign_name", "ad_group_name", "targeting_type", "match_type",
            "keyword_text", "placement", "bidding_strategy", "state",
            "campaign_state", "ad_group_state",
        )
        numeric_fill_fields = ("daily_budget", "ad_group_default_bid", "bid")
        for item in campaigns:
            matched_raw = None
            for key in campaign_match_keys(item):
                matched_raw = raw_by_key.get(key)
                if matched_raw:
                    break
            if not matched_raw:
                continue
            for field in text_fill_fields:
                current = item.get(field)
                incoming = matched_raw.get(field)
                if current in (None, "") and incoming not in (None, ""):
                    item[field] = incoming
            for field in numeric_fill_fields:
                current = _positive_float(item.get(field))
                incoming = _positive_float(matched_raw.get(field))
                if current is None and incoming is not None:
                    item[field] = incoming
        for item in campaigns + raw_campaigns:
            closed_reason = _inactive_ad_state_reason(
                item.get("state"),
                item.get("campaign_state"),
                item.get("ad_group_state"),
                item.get("serving_status"),
            )
            item["is_closed"] = bool(closed_reason)
            item["closed_reason"] = closed_reason
        _merge_lingxing_campaign_states(campaigns + raw_campaigns)
        campaign_context = _campaign_context_from_items(campaigns + raw_campaigns)
        lingxing_product_campaigns = []
        if campaign_context:
            lingxing_product_campaigns = _fetch_lingxing_sp_campaigns_for_product(
                campaign_context.get("sid"),
                campaign_context.get("ads_profile_id"),
                [asin, ad_sku, seller_sku, local_sku],
            )
        _merge_lingxing_product_campaigns(campaigns, lingxing_product_campaigns, campaign_context)

        bid_snapshot = {}
        suggestion_rows = []
        clean_asin = (asin or "").strip()
        clean_shop = (shop_name or (shop if shop and shop != "all" else "")).strip()
        if clean_asin and clean_shop:
            bid_row = conn.execute(text("""
                SELECT snapshot_date, shop_name, asin, business_tier, risk_status,
                       current_bid, effective_bid, configured_bid, final_bid, safe_bid_cap,
                       price, avg_sale_price_d30, actual_cpc_d30, cpc_price_ratio,
                       spend_d30, clicks_d30, orders_d30, latest_report_date, currency
                  FROM ad_bid_tier_snapshot_v2
                 WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM ad_bid_tier_snapshot_v2)
                   AND shop_name = :bshop AND asin = :basin
                 LIMIT 1
            """), {"bshop": clean_shop, "basin": clean_asin}).mappings().first()
            if bid_row:
                bid_snapshot = {
                    "snapshot_date": str(bid_row.get("snapshot_date")) if bid_row.get("snapshot_date") else None,
                    "business_tier": bid_row.get("business_tier"),
                    "risk_status": [x for x in str(bid_row.get("risk_status") or "").split(",") if x],
                    "current_bid": None if bid_row.get("current_bid") is None else _to_float(bid_row.get("current_bid")),
                    "effective_bid": None if bid_row.get("effective_bid") is None else _to_float(bid_row.get("effective_bid")),
                    "configured_bid": None if bid_row.get("configured_bid") is None else _to_float(bid_row.get("configured_bid")),
                    "final_bid": None if bid_row.get("final_bid") is None else _to_float(bid_row.get("final_bid")),
                    "safe_bid_cap": None if bid_row.get("safe_bid_cap") is None else _to_float(bid_row.get("safe_bid_cap")),
                    "price": None if bid_row.get("price") is None else _to_float(bid_row.get("price")),
                    "avg_sale_price_d30": None if bid_row.get("avg_sale_price_d30") is None else _to_float(bid_row.get("avg_sale_price_d30")),
                    "actual_cpc_d30": None if bid_row.get("actual_cpc_d30") is None else _to_float(bid_row.get("actual_cpc_d30")),
                    "cpc_price_ratio": None if bid_row.get("cpc_price_ratio") is None else _to_float(bid_row.get("cpc_price_ratio")),
                    "spend_d30": None if bid_row.get("spend_d30") is None else _to_float(bid_row.get("spend_d30")),
                    "clicks_d30": None if bid_row.get("clicks_d30") is None else _to_int(bid_row.get("clicks_d30")),
                    "orders_d30": None if bid_row.get("orders_d30") is None else _to_int(bid_row.get("orders_d30")),
                    "latest_report_date": str(bid_row.get("latest_report_date")) if bid_row.get("latest_report_date") else None,
                    "currency": bid_row.get("currency") or "",
                }
            suggestion_rows = conn.execute(text("""
                SELECT id, campaign, placement, portfolio, current_bid, suggested_bid,
                       modified_bid, current_placement_pct, suggested_placement_pct,
                       modified_placement_pct, budget_adj_pct, target_acos,
                       review_status, logic_desc, created_at
                  FROM bid_suggestions
                 WHERE shop_name = :bshop AND asin = :basin
                 ORDER BY created_at DESC, id DESC
                 LIMIT 8
            """), {"bshop": clean_shop, "basin": clean_asin}).mappings().all()

        bid_suggestions = [
            {
                "id": row.get("id"),
                "campaign": row.get("campaign"),
                "placement": row.get("placement"),
                "portfolio": row.get("portfolio"),
                "current_bid": None if row.get("current_bid") is None else _to_float(row.get("current_bid")),
                "suggested_bid": None if row.get("suggested_bid") is None else _to_float(row.get("suggested_bid")),
                "modified_bid": None if row.get("modified_bid") is None else _to_float(row.get("modified_bid")),
                "current_placement_pct": None if row.get("current_placement_pct") is None else _to_float(row.get("current_placement_pct")),
                "suggested_placement_pct": None if row.get("suggested_placement_pct") is None else _to_float(row.get("suggested_placement_pct")),
                "modified_placement_pct": None if row.get("modified_placement_pct") is None else _to_float(row.get("modified_placement_pct")),
                "budget_adj_pct": None if row.get("budget_adj_pct") is None else _to_float(row.get("budget_adj_pct")),
                "target_acos": None if row.get("target_acos") is None else _to_float(row.get("target_acos")),
                "review_status": row.get("review_status"),
                "logic_desc": row.get("logic_desc"),
                "created_at": str(row.get("created_at")) if row.get("created_at") else None,
            }
            for row in suggestion_rows
        ]

        currency_fallback = bid_snapshot.get("currency") or summary.get("currency") or ""
        if currency_fallback:
            if not summary.get("currency"):
                summary["currency"] = currency_fallback
            for item in campaigns:
                if not item.get("currency"):
                    item["currency"] = currency_fallback

        result = {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "baseStart": rng["baseStart"], "baseEnd": rng["baseEnd"],
            },
            "summary": summary,
            "bid_snapshot": bid_snapshot,
            "bid_suggestions": bid_suggestions,
            "campaigns": campaigns,
            "raw_campaigns": [],
        }
        _cache_set(cache_key, result)
        return result








@router.get("/ad-bid-risk-products")
@cached_endpoint(ttl=600)
def ad_bid_risk_products(
    date: Optional[str] = None,
    merchandising: Optional[str] = None,
    shop: Optional[str] = None,
    team: Optional[str] = None,
    tag: Optional[str] = None,
    status: Optional[str] = None,
    mature_only: Optional[str] = None,
    page: int = 1,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    parsed_page = max(1, page)
    page_size = 10
    offset = (parsed_page - 1) * page_size

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        name_filter = _resolve_shopname_scope(current_user, db, conn)
        if name_filter == []:
            return {
                "date": date or None, "total": 0, "page": parsed_page,
                "page_size": page_size, "pages": 0, "data": [],
            }

        
        params: Dict[str, Any] = {"d": date or None}
        where = (
            "r.snapshot_date = COALESCE(:d, (SELECT MAX(snapshot_date) FROM ad_bid_tier_snapshot_v2)) "
            "AND r.business_tier IN ('调价观察期', '偏低竞价', '正常竞价', '高竞价')"
        )
        if merchandising and merchandising != "all":
            where += " AND r.merchandising = :merch"
            params["merch"] = merchandising
        if shop and shop != "all":
            where += " AND r.shop_name = :shop"
            params["shop"] = shop
        if team and team != "all":
            where += " AND r.team = :team"
            params["team"] = team
        if tag and tag != "all":
            where += " AND r.business_tier = :tag"
            params["tag"] = tag
        if status and status != "all":
            where += " AND FIND_IN_SET(:status, r.risk_status) > 0"
            params["status"] = status
        if mature_only in ("1", "true"):
            where += (
                " AND EXISTS ("
                "  SELECT 1 FROM new_arrival_monitoring_history mature"
                "   WHERE mature.shop_name COLLATE utf8mb4_0900_ai_ci = r.shop_name"
                "     AND mature.asin COLLATE utf8mb4_0900_ai_ci = r.asin"
                "     AND DATE(mature.shelf_time) <= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
                ")"
            )
        
        where += _shopname_scope_clause(name_filter, params, "r.shop_name", "scope")

        count_row = conn.execute(text(f"""
            SELECT COUNT(*) AS total FROM ad_bid_tier_snapshot_v2 r WHERE {where}
        """), params).mappings().first()
        total = _to_int(count_row["total"]) if count_row else 0

        page_params = dict(params)
        page_params["lim"] = page_size
        page_params["off"] = offset
        rows = conn.execute(text(f"""
            SELECT page.*, MAX(COALESCE(NULLIF(l.local_name, ''), NULLIF(l.item_name, ''))) AS product_name,
                   MAX(l.small_image_url) AS image_url,
                   DATE_FORMAT(MIN(n.shelf_time), '%Y-%m-%d') AS shelf_time,
                   CASE
                       WHEN MIN(n.shelf_time) IS NULL THEN NULL
                       ELSE DATEDIFF(CURDATE(), DATE(MIN(n.shelf_time))) + 1
                   END AS shelf_days
              FROM (
                    SELECT r.snapshot_date, r.shop_name, r.asin, r.merchandising, r.team,
                           r.business_tier, r.price, r.currency, r.spend_d30, r.orders_d30,
                           r.clicks_d30, r.actual_cpc_d30, r.cpc_price_ratio, r.avg_sale_price_d30,
                           r.price_gap_ratio, r.price_basis,
                           r.latest_report_date, r.data_source, r.risk_status, r.reason_codes
                      FROM ad_bid_tier_snapshot_v2 r
                     WHERE {where}
                     ORDER BY FIELD(r.business_tier, '调价观察期', '高竞价', '正常竞价', '偏低竞价'),
                              (FIND_IN_SET('D3无单烧费', r.risk_status) > 0) DESC,
                              r.cpc_price_ratio DESC, r.shop_name, r.asin
                     LIMIT :lim OFFSET :off
              ) page
              LEFT JOIN amz_shop_list s
                ON s.Shop_Name COLLATE utf8mb4_0900_ai_ci = page.shop_name
              LEFT JOIN listing l
                ON l.sid = s.sid AND l.asin COLLATE utf8mb4_0900_ai_ci = page.asin
              LEFT JOIN new_arrival_monitoring_history n
                ON n.sid = s.sid AND n.asin COLLATE utf8mb4_0900_ai_ci = page.asin
             GROUP BY page.snapshot_date, page.shop_name, page.asin, page.merchandising, page.team,
                      page.business_tier, page.price, page.currency, page.spend_d30, page.orders_d30,
                      page.clicks_d30, page.actual_cpc_d30, page.cpc_price_ratio, page.avg_sale_price_d30,
                      page.price_gap_ratio, page.price_basis,
                      page.latest_report_date, page.data_source, page.risk_status, page.reason_codes
             ORDER BY FIELD(page.business_tier, '调价观察期', '高竞价', '正常竞价', '偏低竞价'),
                      page.cpc_price_ratio DESC, page.shop_name, page.asin
        """), page_params).mappings().all()

        data = []
        for row in rows:
            asin = str(row.get("asin") or "")
            shelf_days = None if row.get("shelf_days") is None else _to_int(row["shelf_days"])
            is_protection_period = (shelf_days is not None and 1 <= shelf_days <= 30)
            is_tier = row["business_tier"] in ("偏低竞价", "正常竞价", "高竞价")
            
            visible = {k: v for k, v in row.items() if k != "asin"}
            visible["asin_masked"] = (
                f"{asin[:3]}****{asin[-3:]}" if len(asin) > 6 else "****"
            )
            visible["is_protection_period"] = is_protection_period
            visible["bid_tier_label"] = (
                f"保护期-{row['business_tier']}" if (is_protection_period and is_tier) else row["business_tier"]
            )
            visible["risk_status"] = [x for x in str(row.get("risk_status") or "").split(",") if x]
            visible["reason_codes"] = [x for x in str(row.get("reason_codes") or "").split(",") if x]
            data.append(visible)

        return {
            "date": date or (rows[0]["snapshot_date"] if rows else None),
            "total": total,
            "page": parsed_page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size,
            "data": data,
        }









@router.get("/ad-bid-risk-stats")
def ad_bid_risk_stats(
    date: Optional[str] = None,
    mature_only: Optional[str] = None,
    team: Optional[str] = None,
    shop: Optional[str] = None,
    refresh: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    TIER_ORDER = ["偏低竞价", "正常竞价", "高竞价", "调价观察期"]

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        name_filter = _resolve_shopname_scope(current_user, db, conn)
        cache_key = _ads_cache_key(
            "bid-risk-stats", current_user, _cache_scope_value(name_filter),
            date=date, mature_only=mature_only, team=team, shop=shop,
        )
        cached = None if refresh else _cache_get(cache_key)
        if cached is not None:
            return cached
        if name_filter == []:
            tiers = [{
                "tier": t, "sku_count": 0, "pct": 0,
                "orders_30d": 0, "clicks_30d": 0, "avg_ratio": None, "avg_price": None,
            } for t in TIER_ORDER]
            result = {"snapshot_date": None, "total": 0, "tiers": tiers, "merchandising": []}
            _cache_set(cache_key, result)
            return result

        params: Dict[str, Any] = {"d": date or None}
        where = (
            "r.snapshot_date = COALESCE(:d, (SELECT MAX(snapshot_date) FROM ad_bid_tier_snapshot_v2)) "
            "AND r.business_tier IN ('调价观察期', '偏低竞价', '正常竞价', '高竞价')"
        )
        if team and team != "all":
            where += " AND r.team = :team"
            params["team"] = team
        if shop and shop != "all":
            where += " AND r.shop_name = :shop"
            params["shop"] = shop
        if mature_only in ("1", "true"):
            where += (
                " AND EXISTS ("
                "  SELECT 1 FROM new_arrival_monitoring_history mature"
                "   WHERE mature.shop_name COLLATE utf8mb4_0900_ai_ci = r.shop_name"
                "     AND mature.asin COLLATE utf8mb4_0900_ai_ci = r.asin"
                "     AND DATE(mature.shelf_time) <= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
                ")"
            )
        where += _shopname_scope_clause(name_filter, params, "r.shop_name", "scope")

        
        tier_rows = conn.execute(text(f"""
            SELECT r.business_tier AS tier,
                   COUNT(*) AS sku_count,
                   SUM(COALESCE(r.orders_d30, 0)) AS orders_30d,
                   SUM(COALESCE(r.clicks_d30, 0)) AS clicks_30d,
                   AVG(NULLIF(r.cpc_price_ratio, 0)) AS avg_ratio,
                   AVG(NULLIF(r.price, 0)) AS avg_price
              FROM ad_bid_tier_snapshot_v2 r
             WHERE {where}
             GROUP BY r.business_tier
        """), params).mappings().all()

        
        merch_rows = conn.execute(text(f"""
            SELECT COALESCE(NULLIF(r.merchandising, ''), '未指派') AS merchandising,
                   r.business_tier AS tier,
                   COUNT(*) AS sku_count
              FROM ad_bid_tier_snapshot_v2 r
             WHERE {where}
             GROUP BY COALESCE(NULLIF(r.merchandising, ''), '未指派'), r.business_tier
        """), params).mappings().all()

        date_row = conn.execute(text(f"""
            SELECT MAX(r.snapshot_date) AS snapshot_date FROM ad_bid_tier_snapshot_v2 r WHERE {where}
        """), params).mappings().first()

        tier_map = {r["tier"]: r for r in tier_rows}
        total = sum(_to_int(r["sku_count"]) for r in tier_rows)
        tiers = []
        for t in TIER_ORDER:
            r = tier_map.get(t, {})
            count = _to_int(r.get("sku_count", 0))
            tiers.append({
                "tier": t,
                "sku_count": count,
                "pct": (round(count / total * 1000) / 10) if total > 0 else 0,
                "orders_30d": _to_int(r.get("orders_30d", 0)),
                "clicks_30d": _to_int(r.get("clicks_30d", 0)),
                "avg_ratio": None if r.get("avg_ratio") is None else _to_float(r["avg_ratio"]),
                "avg_price": None if r.get("avg_price") is None else _to_float(r["avg_price"]),
            })

        
        merch_agg: Dict[str, Dict[str, Any]] = {}
        for r in merch_rows:
            m = r["merchandising"] or "未指派"
            if m not in merch_agg:
                merch_agg[m] = {
                    "merchandising": m, "total": 0,
                    "偏低竞价": 0, "正常竞价": 0, "高竞价": 0, "调价观察期": 0,
                }
            c = _to_int(r["sku_count"])
            merch_agg[m][r["tier"]] = c
            merch_agg[m]["total"] += c
        merchandising = sorted(merch_agg.values(), key=lambda x: x["total"], reverse=True)

        result = {
            "snapshot_date": (date_row["snapshot_date"] if date_row and date_row["snapshot_date"] else None),
            "total": total,
            "tiers": tiers,
            "merchandising": merchandising,
        }
        _cache_set(cache_key, result)
        return result
