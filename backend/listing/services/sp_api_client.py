"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import hmac
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import requests

from config import config




LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"

REGION_ENDPOINT = {
    "na": "https://sellingpartnerapi-na.amazon.com",
    "eu": "https://sellingpartnerapi-eu.amazon.com",
    "fe": "https://sellingpartnerapi-fe.amazon.com",
}

AWS_SIGNING_REGION = {
    "na": "us-east-1",
    "eu": "eu-west-1",
    "fe": "us-west-2",
}


MARKETPLACE_REGION = {
    
    "ATVPDKIKX0DER": "na",   
    "A2EUQ1WTGCTBG2": "na",  
    "A1AM78C64UM0Y8": "na",  
    "A2Q3Y263D00KWC": "na",  
    
    "A1F83G8C2ARO7P": "eu",  
    "A28R8C7NBKEWEA": "eu",
    "A1PA6795UKMFR9": "eu",  
    "A13V1IB3VIYZZH": "eu",  
    "APJ6JRA9NG5V4": "eu",   
    "A1RKKUPIHCS9HS": "eu",  
    "A1805IZSGTT6HS": "eu",
    "A2NODRKZP88ZB9": "eu",
    "A33AVAJ2PDY3EV": "eu",
    "A21TJRUUN4KGV": "eu",
    "A17E79C6D8DWNP": "eu",
    "A2VIGQ35RCS4UG": "eu",
    "A1C3SOZRARQ6R3": "eu",
    "AMEN7PMS3EDWL": "eu",
    
    "A1VC38T7YXB528": "fe",  
    "A39IBJ37TRP1C6": "fe",  
    "A19VAU5U5O7RUS": "fe",  
    "A1AJ19PSB66TGU": "fe",
}




def region_for_marketplace(marketplace_id: Optional[str]) -> str:
    """marketplace_id → SP-API region ('na' | 'eu' | 'fe')。未知 → 'eu' fallback。"""
    if not marketplace_id:
        return "eu"
    return MARKETPLACE_REGION.get(marketplace_id, "eu")


def normalize_region(region: Optional[str]) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    v = str(region or "").strip().lower()
    return v if v in REGION_ENDPOINT else None


def endpoint_for_region(region: str) -> str:
    return REGION_ENDPOINT.get(region, REGION_ENDPOINT["eu"])


def signing_region_for_sp_api_region(region: str) -> str:
    return AWS_SIGNING_REGION.get(region, AWS_SIGNING_REGION["eu"])




def _get_sp_api_cfg() -> Dict[str, str]:
    """从 config.listing.sp_api 段拉 4 个凭证 + region(env 已经覆盖到 config)。"""
    return (config.get("listing") or {}).get("sp_api") or {}


def _is_placeholder(v: Any) -> bool:
    """yaml 默认是 'REPLACE_ME_SEE_DOTENV',env 未填时不应该当真值。"""
    return not v or (isinstance(v, str) and v.startswith("REPLACE_ME"))


def _is_valid_value(v: Any) -> bool:
    return not _is_placeholder(v)





_token_cache: Dict[str, Tuple[str, float]] = {}
_token_cache_lock = threading.Lock()


def get_access_token(
    refresh_token: str,
    *,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
) -> str:
    """LWA refresh_token → access_token,带 2h cache(60s 提前刷新窗口)。

    每个 sp_shop_auth.refresh_token 一个 cache entry。
    """
    if not refresh_token:
        raise ValueError("refresh_token is required")

    cfg = _get_sp_api_cfg()
    cid = client_id or cfg.get("client_id")
    secret = client_secret or cfg.get("client_secret")
    if _is_placeholder(cid) or _is_placeholder(secret):
        raise RuntimeError(
            "LISTING_SP_API_CLIENT_ID / LISTING_SP_API_CLIENT_SECRET 未在 .env 配齐"
        )

    now = time.time()
    with _token_cache_lock:
        cached = _token_cache.get(refresh_token)
        if cached and cached[1] > now + 60:
            return cached[0]

    res = requests.post(
        LWA_TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": cid,
            "client_secret": secret,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30,
    )
    try:
        body = res.json()
    except ValueError:
        body = {}

    if not res.ok or not body.get("access_token"):
        msg = body.get("error_description") or body.get("error") or res.text or res.reason
        raise RuntimeError(f"LWA token exchange failed: {msg}")

    token = body["access_token"]
    expires_in = int(body.get("expires_in") or 3600)
    with _token_cache_lock:
        _token_cache[refresh_token] = (token, now + expires_in)
    return token





_RFC3986_SAFE = "-_.~"


def _encode_rfc3986(value: Any) -> str:
    """See the collaboration README for environment and data scope."""
    s = str(value)
    
    return quote(s, safe=_RFC3986_SAFE)


def _query_pairs(params: Dict[str, Any]) -> List[Tuple[str, str]]:
    pairs: List[Tuple[str, str]] = []
    for key, value in params.items():
        if value is None or value == "":
            continue
        if isinstance(value, (list, tuple)):
            for v in value:
                pairs.append((str(key), str(v)))
        else:
            pairs.append((str(key), str(value)))
    return pairs


def _canonical_query_from_pairs(pairs: List[Tuple[str, str]]) -> str:
    encoded = [(_encode_rfc3986(k), _encode_rfc3986(v)) for k, v in pairs]
    encoded.sort()  
    return "&".join(f"{k}={v}" for k, v in encoded)


def _build_query(params: Optional[Dict[str, Any]]) -> str:
    if not params:
        return ""
    s = _canonical_query_from_pairs(_query_pairs(params))
    return "?" + s if s else ""


def _canonical_uri(pathname: str) -> str:
    return "/".join(_encode_rfc3986(seg) for seg in pathname.split("/"))


def _hash_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _hmac(key: bytes | str, value: str) -> bytes:
    if isinstance(key, str):
        key = key.encode("utf-8")
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()


def _amz_dates(now: Optional[datetime] = None) -> Tuple[str, str]:
    now = now or datetime.now(timezone.utc)
    iso = now.strftime("%Y%m%dT%H%M%SZ")
    return iso, iso[:8]


def _sign_sp_api_request(
    *,
    method: str,
    url: str,
    region: str,
    headers: Dict[str, str],
    body: str,
) -> Dict[str, str]:
    """AWS Sig V4 签名 — 只在 AWS_* 凭证都配齐时调用。

    返回更新过的 headers(含 Authorization / x-amz-date / x-amz-content-sha256)。
    """
    cfg = _get_sp_api_cfg()
    access_key = cfg.get("aws_access_key_id") or ""
    secret_key = cfg.get("aws_secret_access_key") or ""
    if _is_placeholder(access_key) or _is_placeholder(secret_key):
        raise RuntimeError("AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY 未配齐(_sign_sp_api_request 不该被调到)")

    parsed = urlparse(url)
    aws_region = signing_region_for_sp_api_region(region)
    service = "execute-api"
    amz_date, date_stamp = _amz_dates()
    payload_hash = _hash_hex(body or "")

    lower: Dict[str, str] = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    lower["host"] = parsed.netloc
    lower["x-amz-date"] = amz_date
    lower["x-amz-content-sha256"] = payload_hash

    signed_names = sorted(lower.keys())
    canonical_headers = "".join(f"{k}:{lower[k]}\n" for k in signed_names)
    signed_headers = ";".join(signed_names)

    
    from urllib.parse import parse_qsl
    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    canonical_query = _canonical_query_from_pairs(query_pairs)

    canonical_request = "\n".join([
        method.upper(),
        _canonical_uri(parsed.path),
        canonical_query,
        canonical_headers,
        signed_headers,
        payload_hash,
    ])

    credential_scope = f"{date_stamp}/{aws_region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        _hash_hex(canonical_request),
    ])

    k_date = _hmac(f"AWS4{secret_key}", date_stamp)
    k_region = _hmac(k_date, aws_region)
    k_service = _hmac(k_region, service)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    return {
        **headers,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": auth,
    }





_signing_logged = False


class SpApiError(RuntimeError):
    """SP-API 调用错误,带 status_code / details / region 上下文。"""

    def __init__(self, message: str, *, status_code: int, details: Any = None, region: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.details = details
        self.region = region


def sp_api_request(
    *,
    refresh_token: str,
    marketplace_id: Optional[str] = None,
    region: Optional[str] = None,
    method: str = "GET",
    path: str,
    query: Optional[Dict[str, Any]] = None,
    body: Optional[Any] = None,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    global _signing_logged

    cfg = _get_sp_api_cfg()
    cid = client_id or cfg.get("client_id")
    secret = client_secret or cfg.get("client_secret")
    if _is_placeholder(cid) or _is_placeholder(secret):
        raise RuntimeError("LISTING_SP_API_CLIENT_ID / LISTING_SP_API_CLIENT_SECRET 未配齐")

    target_region = normalize_region(region) or region_for_marketplace(marketplace_id)
    if method.upper() in {"PUT", "PATCH"} and path.startswith("/listings/2021-08-01/items/"):
        from listing.services import image_cos
        from urllib.parse import unquote
        import json
        image_body = json.loads(body) if isinstance(body, str) else body
        body = image_cos.prepare_body(image_body, sku=unquote(path.rsplit("/", 1)[-1]),
            seller_id=unquote(path.split("/")[-2]), marketplace_id=marketplace_id,
            operation="preview" if (query or {}).get("mode") == "VALIDATION_PREVIEW" else method.upper())
    access_token = get_access_token(refresh_token, client_id=cid, client_secret=secret)
    url = endpoint_for_region(target_region) + path + _build_query(query)

    headers: Dict[str, str] = {
        "x-amz-access-token": access_token,
        "Accept": "application/json",
    }
    body_str: Optional[str] = None
    if body is not None:
        body_str = body if isinstance(body, str) else __import__("json").dumps(body)
        headers["Content-Type"] = "application/json"

    
    aws_key = cfg.get("aws_access_key_id") or ""
    aws_secret = cfg.get("aws_secret_access_key") or ""
    should_sign = _is_valid_value(aws_key) and _is_valid_value(aws_secret)
    if should_sign:
        headers = _sign_sp_api_request(
            method=method, url=url, region=target_region,
            headers=headers, body=body_str or "",
        )

    if not _signing_logged:
        _signing_logged = True
        print(f"[sp-api-client] signing {'ENABLED' if should_sign else 'DISABLED (LWA-only)'}")

    res = requests.request(
        method.upper(),
        url,
        headers=headers,
        data=body_str.encode("utf-8") if body_str else None,
        timeout=60,
    )
    try:
        result = res.json() if res.text else {}
    except ValueError:
        result = {"raw": res.text}

    if not res.ok:
        
        errs = result.get("errors") if isinstance(result, dict) else None
        if isinstance(errs, list) and errs:
            def _fmt(e: Dict[str, Any]) -> str:
                code = f"[{e.get('code')}] " if e.get("code") else ""
                det = f" ({e.get('details')})" if e.get("details") else ""
                return f"{code}{e.get('message', '')}{det}".strip()
            summary = " | ".join(_fmt(e) for e in errs)
        else:
            summary = res.text[:500] if res.text else res.reason
        print(f"[sp-api-error] {method} {path} status={res.status_code}")
        print(f"[sp-api-error] body: {res.text[:4000] if res.text else ''}")
        raise SpApiError(
            f"SP-API {method} {path} failed: {res.status_code} {summary}",
            status_code=res.status_code,
            details=result,
            region=target_region,
        )

    return result if isinstance(result, dict) else {"raw": result}




def search_catalog_items(
    *,
    refresh_token: str,
    marketplace_id: str,
    region: Optional[str] = None,
    keywords: Optional[str] = None,
    identifiers: Optional[str] = None,
    identifiers_type: Optional[str] = None,
    brand_names: Optional[str] = None,
    classification_ids: Optional[str] = None,
    page_size: int = 10,
    locale: Optional[str] = None,
    included_data: str = "summaries,identifiers,images",
) -> Dict[str, Any]:
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="GET", path="/catalog/2022-04-01/items",
        query={
            "marketplaceIds": marketplace_id,
            "keywords": keywords,
            "identifiers": identifiers,
            "identifiersType": identifiers_type,
            "brandNames": brand_names,
            "classificationIds": classification_ids,
            "pageSize": page_size,
            "locale": locale,
            "includedData": included_data,
        },
    )


def search_product_type_definitions(
    *,
    refresh_token: str,
    marketplace_id: str,
    region: Optional[str] = None,
    keywords: Optional[Any] = None,  
    item_name: Optional[str] = None,
    locale: Optional[str] = None,
    search_locale: Optional[str] = None,
) -> Dict[str, Any]:
    normalized_keywords: Optional[str] = None
    if isinstance(keywords, (list, tuple)):
        normalized_keywords = ",".join(str(k) for k in keywords if k)
    elif keywords:
        normalized_keywords = str(keywords)

    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="GET", path="/definitions/2020-09-01/productTypes",
        query={
            "marketplaceIds": marketplace_id,
            "keywords": None if item_name else normalized_keywords,
            "itemName": item_name,
            "locale": locale,
            "searchLocale": search_locale,
        },
    )


def get_product_type_definition(
    *,
    refresh_token: str,
    marketplace_id: str,
    product_type: str,
    region: Optional[str] = None,
    product_type_version: str = "LATEST",
    requirements: str = "LISTING",
    requirements_enforced: str = "ENFORCED",
    locale: str = "en_US",
    seller_id: Optional[str] = None,
) -> Dict[str, Any]:
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="GET",
        path=f"/definitions/2020-09-01/productTypes/{quote(product_type, safe='')}",
        query={
            "marketplaceIds": marketplace_id,
            "sellerId": seller_id,
            "productTypeVersion": product_type_version,
            "requirements": requirements,
            "requirementsEnforced": requirements_enforced,
            "locale": locale,
        },
    )


def put_listings_item(
    *,
    refresh_token: str,
    seller_id: str,
    sku: str,
    marketplace_id: str,
    body: Dict[str, Any],
    region: Optional[str] = None,
    mode: Optional[str] = None,
    issue_locale: Optional[str] = None,
) -> Dict[str, Any]:
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="PUT",
        path=f"/listings/2021-08-01/items/{quote(seller_id, safe='')}/{quote(sku, safe='')}",
        query={
            "marketplaceIds": marketplace_id,
            "mode": mode,
            "issueLocale": issue_locale,
        },
        body=body,
    )


def patch_listings_item(
    *,
    refresh_token: str,
    seller_id: str,
    sku: str,
    marketplace_id: str,
    body: Dict[str, Any],
    region: Optional[str] = None,
    issue_locale: Optional[str] = None,
) -> Dict[str, Any]:
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="PATCH",
        path=f"/listings/2021-08-01/items/{quote(seller_id, safe='')}/{quote(sku, safe='')}",
        query={
            "marketplaceIds": marketplace_id,
            "issueLocale": issue_locale,
        },
        body=body,
    )


def get_listings_item(
    *,
    refresh_token: str,
    seller_id: str,
    sku: str,
    marketplace_id: str,
    region: Optional[str] = None,
    included_data: str = "issues,summaries,attributes",
    issue_locale: Optional[str] = None,
) -> Dict[str, Any]:
    query = {"marketplaceIds": marketplace_id, "includedData": included_data}
    if issue_locale:
        query["issueLocale"] = issue_locale
    return sp_api_request(
        refresh_token=refresh_token, marketplace_id=marketplace_id, region=region,
        method="GET",
        path=f"/listings/2021-08-01/items/{quote(seller_id, safe='')}/{quote(sku, safe='')}",
        query=query,
    )




def fetch_active_sp_auth_for_marketplace(
    engine, marketplace_id: str
) -> Optional[Dict[str, Any]]:
    """从 mwkj.sp_shop_auth 拿 is_active=1 且 marketplace_id 匹配的一行。

    返回 {id, name, seller_id, marketplace_id, region, refresh_token} 或 None。
    上游(router 端点)调这个拿到 refresh_token + seller_id 后再调 sp_api_request。
    """
    from sqlalchemy import text

    sql = """
        SELECT id, name, seller_id, marketplace_id, region, refresh_token
        FROM sp_shop_auth
        WHERE is_active = 1 AND marketplace_id = :mp
        ORDER BY id DESC
        LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"mp": marketplace_id}).mappings().first()
    return dict(row) if row else None
