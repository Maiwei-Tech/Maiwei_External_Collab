"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from config import config

GATEWAY = "https://gw.open.1688.com/openapi/"
METHOD = "com.alibaba.fenxiao.crossborder/product.search.queryProductDetail"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class DetailError(ValueError):
    """Only safe, fixed messages/codes may be returned to users or logs."""


def credentials():
    section = (config.get("listing") or {}).get("ali1688") or {}
    return {k: os.environ.get("LISTING_1688_" + k.upper()) or section.get(k) or ""
            for k in ("app_key", "app_secret", "access_token")}


def configured():
    return all(credentials().values())


def offer_id(value):
    value = str(value or "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value):
        try:
            parsed = urlsplit(value)
            if (parsed.scheme not in ("https", "http")
                    or parsed.hostname not in ("detail.1688.com", "m.1688.com")
                    or parsed.username or parsed.password or parsed.port not in (None, 80, 443)):
                raise ValueError
            match = re.fullmatch(r"/offer/([1-9][0-9]{0,18})\.html/?", parsed.path)
            if not match:
                raise ValueError
            value = match[1]
        except ValueError:
            raise DetailError("采购链接须为 1688 标准商品详情链接；短链接请先展开") from None
    if int(value) > 9223372036854775807:
        raise DetailError("1688 商品编号无效")
    return value


def signed_form(oid, creds):
    if not all(creds.get(k) for k in ("app_key", "app_secret", "access_token")):
        raise DetailError("1688 商品详情接口未配置")
    path = f"param2/1/{METHOD}/{creds['app_key']}"
    form = {"access_token": creds["access_token"],
            "offerDetailParam": json.dumps({"offerId": int(offer_id(oid)), "country": "en"},
                                          separators=(",", ":"))}
    message = path + "".join(k + form[k] for k in sorted(form))
    form["_aop_signature"] = hmac.new(creds["app_secret"].encode(), message.encode(),
                                      hashlib.sha1).hexdigest().upper()
    return GATEWAY + path, form


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def extract_product(payload, oid):
    current = payload
    for _ in range(4):
        if not isinstance(current, dict):
            raise DetailError("1688 返回格式异常")
        if str(current.get("success", True)).lower() != "true" or current.get("error_code"):
            
            raise DetailError("1688 拒绝查询，请检查令牌有效期、接口权限或调用额度")
        if "result" not in current:
            break
        current = current["result"]
    if not isinstance(current, dict) or str(current.get("offerId")) != str(oid):
        raise DetailError("1688 返回的商品编号与采购链接不一致")
    skus = current.get("productSkuInfos") or []
    if (not isinstance(skus, list) or len(skus) > 1000 or any(not isinstance(s, dict) for s in skus)
            or not isinstance(current.get("productShippingInfo") or {}, dict)):
        raise DetailError("1688 商品规格格式异常或超过读取上限，请人工核对")
    return current


def fetch_detail(oid):
    oid = offer_id(oid)
    creds = credentials()
    url, form = signed_form(oid, creds)
    request = Request(url, data=urlencode(form).encode(), method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise DetailError("1688 商品详情超过读取上限")
        product = extract_product(json.loads(raw.decode("utf-8")), oid)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise DetailError("1688 查询超时或暂不可用，可稍后重试；原资料已保留") from None
    except (json.JSONDecodeError, UnicodeError):
        raise DetailError("1688 返回内容无法解析") from None
    
    result = {k: product.get(k) for k in ("offerId", "subject", "subjectTrans", "productAttribute",
              "productSkuInfos", "productShippingInfo", "description")}
    encoded = json.dumps(result, ensure_ascii=False)
    for secret in creds.values():
        encoded = encoded.replace(secret, "[REDACTED]")
    return json.loads(encoded)
