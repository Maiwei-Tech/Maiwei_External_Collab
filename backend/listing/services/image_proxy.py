"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import ipaddress
import re
from typing import Optional, Tuple
from urllib.parse import unquote, urlparse

import requests



MAX_BYTES = 30 * 1024 * 1024  
DOWNLOAD_TIMEOUT_S = 30
MAX_REDIRECTS = 5


class ImageProxyError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _is_private_or_local_hostname(hostname: Optional[str]) -> bool:
    """See the collaboration README for environment and data scope."""
    if not hostname:
        return True
    host = hostname.lower().strip().lstrip("[").rstrip("]")
    if not host:
        return True
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  
    
    if isinstance(ip, ipaddress.IPv4Address):
        return (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_site_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def assert_allowed_public_image_url(url_value: str):
    """See the collaboration README for environment and data scope."""
    try:
        parsed = urlparse(url_value)
    except Exception:
        raise ImageProxyError("Invalid image URL.", 400)
    if parsed.scheme not in ("http", "https"):
        raise ImageProxyError("Only http/https image URLs can be downloaded.", 400)
    if parsed.username or parsed.password:
        raise ImageProxyError("URL with credentials is not allowed.", 400)
    if _is_private_or_local_hostname(parsed.hostname):
        raise ImageProxyError("Private/local hostname is not allowed.", 400)
    return parsed


_FILENAME_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_FILENAME_WHITESPACE = re.compile(r"\s+")
_FILENAME_EXT_RE = re.compile(r"\.(jpe?g|png|webp|gif|avif|bmp)$", re.IGNORECASE)


def _image_extension_for_content_type(content_type: str) -> str:
    """See the collaboration README for environment and data scope."""
    base = (content_type or "").split(";")[0].strip().lower()
    return {
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/gif": "gif",
        "image/avif": "avif",
        "image/bmp": "bmp",
    }.get(base, "jpg")


def safe_download_filename(url_value: str, content_type: str, fallback: str = "product-image") -> str:
    """See the collaboration README for environment and data scope."""
    name = fallback
    try:
        parsed = urlparse(url_value)
        
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            try:
                name = unquote(parts[-1]) or fallback
            except Exception:
                name = parts[-1] or fallback
    except Exception:
        pass
    name = _FILENAME_BAD_CHARS.sub("_", str(name or fallback))
    name = _FILENAME_WHITESPACE.sub(" ", name).strip()[:160] or fallback
    if not _FILENAME_EXT_RE.search(name):
        name = f"{name}.{_image_extension_for_content_type(content_type)}"
    return name


def content_disposition_attachment(filename: str) -> str:
    """See the collaboration README for environment and data scope."""
    fallback = "product-image.jpg"
    name = filename or fallback
    
    ascii_name = re.sub(r'[^\x20-\x7E]+', '_', name).replace('"', "'")
    from urllib.parse import quote
    encoded = quote(name, safe="")
    
    for ch in ["(", ")", "*", "'"]:
        encoded = encoded.replace(ch, f"%{ord(ch):02X}")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}'


def load_public_image_for_download(url_value: str) -> Tuple[str, bytes]:
    """See the collaboration README for environment and data scope."""
    assert_allowed_public_image_url(url_value)

    current = url_value
    for _ in range(MAX_REDIRECTS + 1):
        try:
            res = requests.get(current, timeout=DOWNLOAD_TIMEOUT_S, allow_redirects=False, stream=False)
        except requests.RequestException as exc:
            raise ImageProxyError(f"Image fetch failed: {type(exc).__name__}", 502) from None

        if res.status_code in (301, 302, 303, 307, 308):
            loc = res.headers.get("location")
            if not loc:
                break
            
            from urllib.parse import urljoin
            current = urljoin(current, loc)
            assert_allowed_public_image_url(current)  
            continue
        break

    if not res.ok:
        raise ImageProxyError(f"Image download failed: {res.status_code}", res.status_code)

    content_type = res.headers.get("content-type") or "application/octet-stream"
    base_type = content_type.split(";")[0].strip().lower()
    if base_type and not base_type.startswith("image/") and base_type != "application/octet-stream":
        raise ImageProxyError(f"Remote URL is not an image ({base_type}).", 415)

    
    try:
        cl = int(res.headers.get("content-length") or "0")
        if cl > MAX_BYTES:
            raise ImageProxyError(f"Image too large: {cl} bytes (max {MAX_BYTES}).", 413)
    except ValueError:
        pass

    buf = res.content
    if len(buf) > MAX_BYTES:
        raise ImageProxyError(f"Image too large after read: {len(buf)} bytes.", 413)
    return content_type, buf
