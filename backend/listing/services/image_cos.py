"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import copy
import hashlib
import hmac
import http.client
import ipaddress
from io import BytesIO
import json
import os
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, urljoin, urlsplit

from PIL import Image, ImageOps
import requests

from local_image_store import BACKEND_DIR, _image_info, _write_atomic, find_source

ROOT = BACKEND_DIR / "artwork_uploads" / ".spapi-cos"
MAX_BYTES = 20 * 1024 * 1024
DEFAULT_TIMEOUT = (20, 30)
_convert_slot = threading.BoundedSemaphore(1)


class CosImageError(RuntimeError):
    pass


def _setting(name, default=""):
    from config import config
    field, env = {
        "enabled": ("enabled", "LISTING_COS_ENABLED"),
        "bucket": ("bucket", "COS_BUCKET"), "region": ("region", "COS_REGION"),
        "public_base": ("public_base_url", "IMAGE_PUBLIC_BASE_URL"),
        "secret_id": ("secret_id", "COS_SECRET_ID"), "secret_key": ("secret_key", "COS_SECRET_KEY"),
        "token": ("security_token", "COS_SECURITY_TOKEN"),
    }[name]
    value = os.environ.get(env)
    if value is None or value == "":
        value = ((config.get("listing") or {}).get("cos") or {}).get(field)
    if value is None or value == "":
        value = default
    return str(value).strip()


def is_enabled():
    return _setting("enabled", "1").lower() in {"1", "true", "yes", "on"}


def is_cos_url(url):
    base = _setting("public_base", "https://internal.example.invalid").rstrip("/")
    if not isinstance(url, str):
        return False
    match = re.fullmatch(re.escape(base) + r"/products/([a-f0-9]{2})/([a-f0-9]{2})/([a-f0-9]{64})\.jpg", url)
    return bool(match and match[1] == match[3][:2] and match[2] == match[3][2:4])


def cos_url_regexp():
    """Read-side recognition for the existing SQLite/MySQL image predicates."""
    base = _setting('public_base','https://internal.example.invalid').rstrip('/')
    try:
        parsed = urlsplit(base)
        if (parsed.scheme != 'https' or not re.fullmatch(r'[A-Za-z0-9.-]+',parsed.hostname or '')
                or parsed.username or parsed.password or parsed.port not in (None,443)
                or parsed.path or parsed.query or parsed.fragment):
            return r'(?!)'
    except ValueError:
        return r'(?!)'
    
    literal = "".join(ch if ch.isalnum() or ch in "/:_-" else f"[{ch}]" for ch in base)
    return "^" + literal + r"/products/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{64}[.]jpg$"


def _configuration():
    bucket = _setting("bucket", "amazon-images-1384613034")
    region = _setting("region", "ap-singapore")
    base = _setting("public_base", "https://internal.example.invalid").rstrip("/")
    parsed = urlsplit(base)
    if (not re.fullmatch(r"[a-z0-9-]+-\d+", bucket)
            or not re.fullmatch(r"[a-z0-9-]+", region)
            or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        raise CosImageError("COS_CONFIG_INVALID：请检查商品图片通道配置")
    if any(not _setting(k) or _setting(k).startswith("REPLACE_") for k in ("secret_id", "secret_key")):
        raise CosImageError("COS_CREDENTIALS_MISSING：请配置服务端COS专用凭证")
    return f"{bucket}.cos.{region}.myqcloud.com", base


def _authorization(method, path, headers, *, key_time=None):
    key_time = key_time or f"{int(time.time()) - 30};{int(time.time()) + 600}"
    pairs = sorted((quote(k.lower(), safe="-_.~"), quote(str(v), safe="-_.~")) for k, v in headers.items())
    names = ";".join(k for k, _ in pairs)
    canonical = "&".join(f"{k}={v}" for k, v in pairs)
    http_string = f"{method.lower()}\n{path}\n\n{canonical}\n"
    to_sign = f"sha1\n{key_time}\n{hashlib.sha1(http_string.encode()).hexdigest()}\n"
    signing_key = hmac.new(_setting("secret_key").encode(), key_time.encode(), hashlib.sha1).hexdigest()
    signature = hmac.new(signing_key.encode(), to_sign.encode(), hashlib.sha1).hexdigest()
    return (f"q-sign-algorithm=sha1&q-ak={_setting('secret_id')}&q-sign-time={key_time}"
            f"&q-key-time={key_time}&q-header-list={names}&q-url-param-list=&q-signature={signature}")


def _origin_request(method, key, *, content=None, timeout=None):
    host, _ = _configuration()
    path = "/" + key  
    headers = {"Host": host}
    if _setting("token"):
        headers["x-cos-security-token"] = _setting("token")
    if content is not None:
        import base64
        headers.update({"Content-Type": "image/jpeg", "Content-Length": str(len(content)),
                        "Content-MD5": base64.b64encode(hashlib.md5(content).digest()).decode(),
                        "x-cos-meta-sha256": hashlib.sha256(content).hexdigest(),
                        "x-cos-storage-class": "STANDARD", "Content-Disposition": "inline",
                        "Cache-Control": "public, max-age=31536000, immutable"})
    headers["Authorization"] = _authorization(method, path, headers)
    return requests.request(method, f"https://{host}{path}", data=content, headers=headers,
                            
                            
                            timeout=DEFAULT_TIMEOUT if timeout is None else timeout,
                            allow_redirects=False)


def _public_host(url):
    parsed = urlsplit(url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
        raise CosImageError("IMAGE_SOURCE_INVALID：图片地址无效")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise CosImageError("IMAGE_SOURCE_INVALID：不支持内部网络图片地址")
    return sorted({item[4][0] for item in addresses}, key=lambda ip: ":" in ip)[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname, port, address):
        super().__init__(hostname, port, timeout=15, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), timeout=5)
        self.sock.settimeout(15)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


def _download(url, *, cdn=False, source=False):
    """Bounded downloads; redirects stay on the trusted bed/CDN host family."""
    from listing.services.image_local_backup import is_bed_host
    _, base = _configuration()
    source_host = urlsplit(url).hostname
    for _ in range(4):
        if cdn:
            if not url.startswith(base + "/products/"):
                raise CosImageError("CDN_NOT_READY：CDN地址发生变化")
        elif not is_bed_host(urlsplit(url).hostname) and not (source and urlsplit(url).hostname == source_host):
            raise CosImageError("IMAGE_SOURCE_INVALID：仅支持已知图床来源")
        address = _public_host(url)
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        connection = (_PinnedHTTPSConnection(parsed.hostname, port, address) if parsed.scheme == "https"
                      else http.client.HTTPConnection(address, port, timeout=15))
        try:
            
            connection.request("GET", parsed.path + ("?" + parsed.query if parsed.query else ""),
                               headers={"Host": parsed.netloc, "Accept-Encoding": "identity", "User-Agent": "Portal-SPAPI-Image"})
            response = connection.getresponse()
            if not cdn and response.status in {301, 302, 303, 307, 308}:
                url = urljoin(url, response.getheader("Location") or "")
                continue
            if response.status != 200:
                raise CosImageError("CDN_NOT_READY" if cdn else "IMAGE_SOURCE_UNAVAILABLE")
            if int(response.getheader("Content-Length") or 0) > MAX_BYTES:
                raise CosImageError("IMAGE_TOO_LARGE：提交图片最多20MB")
            buf = bytearray()
            while chunk := response.read(64 * 1024):
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    raise CosImageError("IMAGE_TOO_LARGE：提交图片最多20MB")
            if cdn and response.getheader("Content-Type", "").split(";")[0].lower() != "image/jpeg":
                raise CosImageError("CDN_NOT_READY：CDN图片类型不正确")
            return bytes(buf)
        finally:
            connection.close()
    raise CosImageError("IMAGE_SOURCE_UNAVAILABLE：图片重定向过多")


def _validate(content):
    if not content or len(content) > MAX_BYTES:
        raise CosImageError("IMAGE_TOO_LARGE：图片为空或超过20MB")
    ext, mime, width, height = _image_info(BytesIO(content))
    if width * height > 40_000_000:
        raise CosImageError("IMAGE_PIXELS_EXCEEDED：图片像素超过4000万")
    with _convert_slot, Image.open(BytesIO(content)) as image:
        image.load()  
    return ext


def _local_original(engine, url, sku):
    path = find_source(url, verify=True, original_only=True)
    if path is None and engine is not None and sku:
        from listing.services.local_image_display import register_page
        register_page(engine, {"sku": sku, "url": url})
        path = find_source(url, verify=True, original_only=True)
    if path is None and engine is not None:
        
        
        from sqlalchemy import text
        from listing.constants import LISTING_PRODUCT_IMAGES_TABLE
        from local_image_store import remember_source
        with engine.connect() as connection:
            rows = connection.execute(text(
                f"SELECT source_url,image_md5 FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                "WHERE image_url_hash=MD5(:url) AND image_url=:url AND image_type='artwork' "
                "ORDER BY id DESC LIMIT 4"), {"url": url}).all()
        for source_path, md5 in rows:
            if re.fullmatch(r"[a-fA-F0-9]{32}", md5 or ""):
                remember_source(url, source_path, md5=md5.lower())
                path = find_source(url, verify=True, original_only=True)
                if path is not None:
                    break
    if path is not None and path.stat().st_size <= MAX_BYTES:
        return path.read_bytes()
    
    from listing.services.image_local_backup import resolve_local_backup_file
    mirror = resolve_local_backup_file(url)
    if mirror and mirror.stat().st_size <= MAX_BYTES:
        return mirror.read_bytes()
    raise CosImageError("LOCAL_BACKUP_MISSING：图床不可用且缺少可核验原图，请重新上传原图")


def _source_bytes(engine, url, sku):
    from listing.services import image_cdn, feishu_listing
    from local_image_store import is_local_product_url, read_local_product_image
    if is_local_product_url(url):
        return read_local_product_image(url, max_bytes=MAX_BYTES)[1]
    if engine is None:
        from listing.db import get_db_engine
        engine = get_db_engine()
    if image_cdn.is_image_bed_url(url):
        return _local_original(engine, url, sku)
    if image_cdn._is_db_image_cache_url(url):
        row = image_cdn.get_db_cached_image(engine, image_cdn._cache_key_from_db_cache_url(url))
        if row and row.get("image_blob"):
            return bytes(row["image_blob"])
    if image_cdn._is_internal_image_cache_url(url):
        path = image_cdn._local_static_path(url)
        if path and path.stat().st_size <= MAX_BYTES:
            return path.read_bytes()
    if feishu_listing._is_allowed_feishu_image_url(url):
        cached = image_cdn._read_local_cached_bytes(engine,
            file_token=image_cdn._feishu_file_token(url) or "", source_url=url) if engine is not None else None
        return cached[1] if cached else feishu_listing.download_image(url)[1]
    if urlsplit(url).scheme in {"http", "https"}:
        return _download(url, source=True)
    raise CosImageError("LOCAL_BACKUP_MISSING：缺少可核验的提交原图")


def _final_image(content):
    ext = _validate(content)
    raw_hash = hashlib.sha256(content).hexdigest()
    _write_atomic(ROOT / "originals" / f"{raw_hash}.{ext}", content)
    with _convert_slot, Image.open(BytesIO(content)) as image:
        image = ImageOps.exif_transpose(image)
        rgba = image.convert("RGBA")
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        output = BytesIO()
        rgb.save(output, format="JPEG", quality=95, optimize=True)
    final = output.getvalue()
    if len(final) > MAX_BYTES:
        raise CosImageError("IMAGE_TOO_LARGE：转码后图片超过20MB")
    return final, raw_hash


def _publish(final, *, original_sha, source_url, context, timeout=None):
    digest = hashlib.sha256(final).hexdigest()
    key = f"products/{digest[:2]}/{digest[2:4]}/{digest}.jpg"
    _, base = _configuration()
    url = f"{base}/{key}"
    _write_atomic(ROOT / "final" / f"{digest}.jpg", final)
    record = {"sha256": digest, "original_sha256": original_sha, "object_key": key,
              "public_url": url, "bytes": len(final), "source_url": source_url,
              "amazon_processing_status": "unverified"}
    previous = ROOT / "objects" / f"{digest}.json"
    if original_sha is None and previous.is_file():
        old = json.loads(previous.read_text(encoding="utf-8"))
        record["original_sha256"] = old.get("original_sha256")
        record["source_url"] = old.get("source_url") or source_url
    _write_atomic(ROOT / "objects" / f"{digest}.json", json.dumps(record, ensure_ascii=False).encode())
    with _origin_request("HEAD", key, timeout=timeout) as head:
        present = (head.status_code == 200 and head.headers.get("Content-Length") == str(len(final))
                   and head.headers.get("x-cos-meta-sha256") == digest)
        if head.status_code not in {200, 404}:
            raise CosImageError("COS_ORIGIN_UNAVAILABLE：无法检查COS源对象")
    if not present:
        network_errors = (requests.RequestException, OSError, http.client.HTTPException)
        try:
            with _origin_request("PUT", key, content=final, timeout=timeout) as uploaded:
                if uploaded.status_code not in {200, 201}:
                    raise CosImageError("COS_UPLOAD_FAILED：COS上传未成功")
        except network_errors:
            
            
            record["upload_response"] = "unknown"
            _write_atomic(previous, json.dumps(record, ensure_ascii=False).encode())
            verified = False
            for attempt in range(3):
                if attempt:
                    time.sleep(2)
                try:
                    with _origin_request("HEAD", key, timeout=(5, 10)) as head:
                        verified = (head.status_code == 200
                                    and head.headers.get("Content-Length") == str(len(final))
                                    and head.headers.get("x-cos-meta-sha256") == digest)
                except network_errors:
                    continue
                if verified:
                    break
            if not verified:
                raise CosImageError("COS_UPLOAD_UNKNOWN：上传回执未确定，源对象尚未核验；原图和最终字节已保留，请稍后核验") from None
            record["origin_verification"] = "verified_after_upload_error"
            _write_atomic(previous, json.dumps(record, ensure_ascii=False).encode())
        else:
            with _origin_request("HEAD", key, timeout=timeout) as verified:
                if (verified.status_code != 200 or verified.headers.get("Content-Length") != str(len(final))
                        or verified.headers.get("x-cos-meta-sha256") != digest):
                    raise CosImageError("COS_ORIGIN_UNAVAILABLE：COS源对象核验未通过")
    if hashlib.sha256(_download(url, cdn=True)).hexdigest() != digest:
        raise CosImageError("CDN_NOT_READY：CDN内容核验未通过，请稍后重试")
    from local_image_store import remember_source
    remember_source(url, ROOT / "final" / f"{digest}.jpg", md5=hashlib.md5(final).hexdigest())
    ref = {**record, **context, "submission_source_url": source_url,
           "prepared_at": int(time.time()), "status": "cdn_ready_amazon_unverified"}
    identity = hashlib.sha256(json.dumps({**context, "source_url": source_url}, sort_keys=True).encode()).hexdigest()
    _write_atomic(ROOT / "references" / digest / f"{identity}.json", json.dumps(ref, ensure_ascii=False).encode())
    return url


def _prepare_url(engine, url, *, sku=None, context=None, resolve=None):
    """All product images use COS; legacy URLs identify archived source bytes only."""
    if not is_enabled():
        raise CosImageError("COS_DISABLED：商品图片通道已停用，请联系管理员")
    _host, base = _configuration()
    if not isinstance(url, str) or not url.strip():
        return url
    url = url.strip()
    if url.startswith(base + "/"):
        match = re.fullmatch(re.escape(base) + r"/products/([a-f0-9]{2})/([a-f0-9]{2})/([a-f0-9]{64})\.jpg", url)
        if not match or match[1] != match[3][:2] or match[2] != match[3][2:4]:
            raise CosImageError("COS_IMAGE_INVALID：只允许已备份的哈希商品图")
        path = ROOT / "final" / f"{match[3]}.jpg"
        if not path.is_file():
            
            
            
            key = url.removeprefix(base + "/")
            with _origin_request("HEAD", key) as head:
                size = int(head.headers.get("Content-Length") or 0)
                if (head.status_code != 200 or not 0 < size <= MAX_BYTES
                        or head.headers.get("x-cos-meta-sha256") != match[3]):
                    raise CosImageError("LOCAL_BACKUP_MISSING：缺少本地备份且COS源对象未通过核验")
            downloaded = _download(url, cdn=True)
            if len(downloaded) != size or hashlib.sha256(downloaded).hexdigest() != match[3]:
                raise CosImageError("CDN_NOT_READY：跨服务图片内容核验未通过")
            if _validate(downloaded) != "jpg":
                raise CosImageError("COS_IMAGE_INVALID：COS商品图必须为JPEG")
            _write_atomic(path, downloaded)
        if path.stat().st_size > MAX_BYTES:
            raise CosImageError("LOCAL_BACKUP_MISMATCH：COS图片备份超过20MB")
        final = path.read_bytes()
        if hashlib.sha256(final).hexdigest() != match[3]:
            raise CosImageError("LOCAL_BACKUP_MISMATCH：COS图片备份哈希不符")
        return _publish(final, original_sha=None, source_url=url, context=context or {"sku": sku})
    final, raw_hash = _final_image(_source_bytes(engine, url, sku))
    return _publish(final, original_sha=raw_hash, source_url=url, context=context or {"sku": sku})


def prepare_url(engine, url, *, sku=None, context=None, resolve=None):
    try:
        return _prepare_url(engine, url, sku=sku, context=context, resolve=resolve)
    except CosImageError:
        raise
    except Exception:
        
        raise CosImageError("COS_PREPARE_FAILED：商品图片通道未就绪，请检查服务端配置或稍后重试") from None


def upload_bytes(content, *, source_url="", context=None, timeout=None):
    """Used by website, AI and ERP uploaders; credentials never enter the response."""
    if not is_enabled():
        raise CosImageError("COS_DISABLED：商品图片通道已停用，请联系管理员")
    try:
        final, raw_hash = _final_image(content)
        return _publish(final, original_sha=raw_hash,
                        source_url=source_url or "sha256:" + raw_hash,
                        context=context or {"operation": "product_upload"}, timeout=timeout)
    except CosImageError:
        raise
    except Exception:
        raise CosImageError("COS_UPLOAD_FAILED：商品图片上传未就绪，请稍后重试") from None


def prepare_body(body, *, sku=None, seller_id=None, marketplace_id=None, operation="prepare", engine=None):
    if not isinstance(body, dict):
        return body
    result = copy.deepcopy(body)
    memo = {}
    context = {"sku": sku, "seller_id": seller_id, "marketplace_id": marketplace_id,
               "operation": operation, "snapshot_sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}

    def visit(value, role):
        if isinstance(value, str):
            key = (value, role)
            if key not in memo:
                memo[key] = prepare_url(engine, value, sku=sku, context={**context, "role": role})
            return memo[key]
        if isinstance(value, list):
            return [visit(item, role) for item in value]
        if isinstance(value, dict):
            return {key: visit(item, role) if key in {"media_location", "url"} or isinstance(item, (list, dict)) else item
                    for key, item in value.items()}
        return value

    for name, value in result.get("attributes", {}).items():
        if "image" in name or "media_location" in name:
            result["attributes"][name] = visit(value, name)
    for patch in result.get("patches", []):
        path = patch.get("path", "")
        if path.startswith("/attributes/") and ("image" in path or "media_location" in path) and "value" in patch:
            patch["value"] = visit(patch["value"], path)
    if result != body or any(urlsplit(value).hostname == urlsplit(_setting("public_base", "https://internal.example.invalid")).hostname
                             for (value, role) in memo):
        
        
        record = {**context, "body": result, "prepared_at": int(time.time()),
                  "amazon_processing_status": "unverified"}
        key = hashlib.sha256(json.dumps({**context, "body": result}, sort_keys=True).encode()).hexdigest()
        _write_atomic(ROOT / "requests" / f"{key}.json", json.dumps(record, ensure_ascii=False).encode())
    return result
