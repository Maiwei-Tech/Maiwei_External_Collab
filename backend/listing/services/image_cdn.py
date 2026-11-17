"""Listing 图片 URL 公网化与内部缓存。

Amazon SP-API 不能拉取需要飞书鉴权的 drive download URL,也经常从海外机房
拉不动国内图床 URL。图片上传与提交统一使用 COS/CDN；旧图床、飞书与
内部缓存只作为可核验的来源。历史展示映射保留，普通读取不触发迁移。
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urlparse

from sqlalchemy import text

from config import config
from listing.constants import FS_DATA_TABLE, FS_IMAGE_CACHE_TABLE, FS_IMAGE_TABLE
from listing.services import artwork_upload as awu
from listing.services import feishu_listing as fsl

SUPERBED_INTERNATIONAL_HOST_SUFFIXES = ("superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn")
DISPLAY_IMAGE_HOST_SUFFIXES = SUPERBED_INTERNATIONAL_HOST_SUFFIXES
INTERNAL_IMAGE_CACHE_PREFIX = "/static/listing-image-cache"
DB_IMAGE_CACHE_PREFIX = "/api/listing/image-cache"


def _feishu_file_token(url: str) -> Optional[str]:
    try:
        p = urlparse(url)
    except Exception:
        return None
    parts = [part for part in p.path.split("/") if part]
    try:
        idx = parts.index("medias")
    except ValueError:
        return None
    if idx + 1 >= len(parts):
        return None
    return parts[idx + 1].strip() or None


def _feishu_media_download_url(
    file_token: str,
    *,
    record_id: Optional[str] = None,
    field_id: Optional[str] = None,
) -> str:
    url = f"https://open.feishu.cn/open-apis/drive/v1/medias/{file_token}/download"
    if not record_id or not field_id:
        return url
    table_id = ((config.get("listing") or {}).get("feishu") or {}).get("table_id")
    if not table_id:
        return url
    extra = {
        "bitablePerm": {
            "tableId": table_id,
            "attachments": {field_id: {record_id: [file_token]}},
        }
    }
    encoded = quote(json.dumps(extra, ensure_ascii=False, separators=(",", ":")), safe="")
    return f"{url}?extra={encoded}"


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    host = (host or "").lower().strip()
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in suffixes)


def _internal_cache_url_part(url: str) -> Optional[str]:
    if not isinstance(url, str):
        return None
    text = url.strip()
    if text.startswith(f"{INTERNAL_IMAGE_CACHE_PREFIX}/"):
        return text
    try:
        path = urlparse(text).path
    except Exception:
        return None
    return path if path.startswith(f"{INTERNAL_IMAGE_CACHE_PREFIX}/") else None


def _db_cache_url_part(url: str) -> Optional[str]:
    if not isinstance(url, str):
        return None
    text = url.strip()
    if text.startswith(f"{DB_IMAGE_CACHE_PREFIX}/"):
        return text
    try:
        path = urlparse(text).path
    except Exception:
        return None
    return path if path.startswith(f"{DB_IMAGE_CACHE_PREFIX}/") else None


def _cache_key_from_db_cache_url(url: str) -> Optional[str]:
    try:
        path = urlparse(url).path or url
    except Exception:
        path = url
    key = unquote(Path(path).name or "").strip()
    return key or None


def _is_internal_image_cache_url(url: str) -> bool:
    return _internal_cache_url_part(url) is not None


def _is_db_image_cache_url(url: str) -> bool:
    return _db_cache_url_part(url) is not None


def _is_image_bed_url(url: str) -> bool:
    from listing.services.image_cos import is_cos_url
    if is_cos_url(url):
        return True
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return _host_matches(host, DISPLAY_IMAGE_HOST_SUFFIXES)


def _is_display_image_url(url: str) -> bool:
    from listing.services.image_cos import is_cos_url
    if is_cos_url(url):
        return True
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return _host_matches(host, DISPLAY_IMAGE_HOST_SUFFIXES)


def is_image_bed_url(url: str) -> bool:
    return _is_image_bed_url(url)


def _is_public_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _generic_url_token(url: str) -> str:
    return "url-" + hashlib.md5(url.encode("utf-8")).hexdigest()


def _cache_key_for_source(source_url: str, file_token: str) -> str:
    if file_token and len(file_token) <= 96:
        return awu._safe_filename(file_token)
    return "url-" + hashlib.md5(source_url.encode("utf-8")).hexdigest()


def _db_image_cache_url(cache_key: str) -> str:
    return f"{DB_IMAGE_CACHE_PREFIX}/{quote(cache_key, safe='')}"


def _is_image_attr(image_kind: Optional[str]) -> bool:
    name = (image_kind or "").lower()
    return "image" in name or "media_location" in name


def _parse_jsonish(value: Any) -> Any:
    cur = value
    for _ in range(4):
        if not isinstance(cur, str):
            break
        s = cur.strip()
        if not s:
            return ""
        if s[0] not in "[{\"":
            break
        try:
            nxt = json.loads(s)
        except (TypeError, ValueError):
            break
        if nxt == cur:
            break
        cur = nxt
    return cur


def collect_image_urls(value: Any) -> List[str]:
    """Extract image URLs from text, JSON strings, Feishu attachment dicts, or arrays."""
    urls: List[str] = []
    seen: set[str] = set()

    def add(url: str) -> None:
        u = (url or "").strip().strip(",")
        if (
            u.lower().startswith(("http://", "https://"))
            or _is_internal_image_cache_url(u)
            or _is_db_image_cache_url(u)
        ) and u not in seen:
            seen.add(u)
            urls.append(u)

    def visit(item: Any) -> None:
        item = _parse_jsonish(item)
        if not item:
            return
        if isinstance(item, str):
            for part in item.replace("\r", "\n").split("\n"):
                add(part)
            return
        if isinstance(item, (list, tuple)):
            for sub in item:
                visit(sub)
            return
        if isinstance(item, dict):
            for key in ("url", "tmp_url", "file_url", "src", "text"):
                if item.get(key):
                    visit(item[key])
                    return
            token = str(item.get("file_token") or "").strip()
            if token:
                add(_feishu_media_download_url(token))

    visit(value)
    return urls


def _content_extension(content_type: str, url: str) -> str:
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct == "image/jpeg":
        return ".jpg"
    if ct == "image/png":
        return ".png"
    if ct == "image/webp":
        return ".webp"
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"} else ".jpg"


def _lookup_cached_url(engine: Any, *, source_url: str, file_token: str) -> Optional[str]:
    sql = text(f"""
        SELECT imgbed_url
        FROM {FS_IMAGE_TABLE}
        WHERE status = 'success'
          AND imgbed_url IS NOT NULL
          AND imgbed_url <> ''
          AND (file_token = :file_token OR source_url = :source_url)
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"file_token": file_token, "source_url": source_url}).mappings().first()
    url = (row or {}).get("imgbed_url") if row else None
    url = str(url).strip() if url else ""
    return url if url and _is_image_bed_url(url) else None


def _lookup_cached_display_url(engine: Any, *, source_url: str, file_token: str) -> Optional[str]:
    sql = text(f"""
        SELECT imgbed_url
        FROM {FS_IMAGE_TABLE}
        WHERE status = 'success'
          AND imgbed_url IS NOT NULL
          AND imgbed_url <> ''
          AND (file_token = :file_token OR source_url = :source_url)
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"file_token": file_token, "source_url": source_url}).mappings().first()
    url = (row or {}).get("imgbed_url") if row else None
    url = str(url).strip() if url else ""
    return url if url and _is_display_image_url(url) else None


def _lookup_cached_image_bed_url(engine: Any, *, source_url: str, file_token: str) -> Optional[str]:
    sql = text(f"""
        SELECT imgbed_url
        FROM {FS_IMAGE_TABLE}
        WHERE status = 'success'
          AND imgbed_url IS NOT NULL
          AND imgbed_url <> ''
          AND (file_token = :file_token OR source_url = :source_url)
        ORDER BY updated_at DESC, id DESC
        LIMIT 20
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"file_token": file_token, "source_url": source_url}).mappings().all()
    for row in rows:
        url = str((row or {}).get("imgbed_url") or "").strip()
        if url and _is_image_bed_url(url):
            return url
    return None


def _lookup_source_url_for_internal_cache(engine: Any, internal_url: str) -> Optional[str]:
    sql = text(f"""
        SELECT source_url, file_token
        FROM {FS_IMAGE_TABLE}
        WHERE imgbed_url = :internal_url
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"internal_url": internal_url}).mappings().first()
    if not row:
        return None
    source_url = str(row.get("source_url") or "").strip()
    if source_url:
        return source_url
    file_token = str(row.get("file_token") or "").strip()
    return _feishu_media_download_url(file_token) if file_token else None


def _lookup_source_for_db_cache(engine: Any, db_cache_url: str) -> tuple[Optional[str], Optional[str]]:
    cache_key = _cache_key_from_db_cache_url(db_cache_url)
    if not cache_key:
        return None, None
    sql = text(f"""
        SELECT source_url, file_token
        FROM {FS_IMAGE_CACHE_TABLE}
        WHERE cache_key = :cache_key
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"cache_key": cache_key}).mappings().first()
    if not row:
        return None, None
    source_url = str(row.get("source_url") or "").strip() or None
    file_token = str(row.get("file_token") or "").strip() or None
    if not source_url and file_token:
        source_url = _feishu_media_download_url(file_token)
    return source_url, file_token


def ensure_db_image_cache_table(engine: Any) -> None:
    """Read-only compatibility check; schema setup belongs to explicit migrations."""
    with engine.connect() as conn:
        conn.execute(text(f"SELECT cache_key FROM {FS_IMAGE_CACHE_TABLE} LIMIT 0"))


def _lookup_db_cached_image_url(engine: Any, *, source_url: str, file_token: str) -> Optional[str]:
    ensure_db_image_cache_table(engine)
    cache_key = _cache_key_for_source(source_url, file_token)
    sql = text(f"""
        SELECT cache_key
        FROM {FS_IMAGE_CACHE_TABLE}
        WHERE cache_key = :cache_key OR (:file_token <> '' AND file_token = :file_token)
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"cache_key": cache_key, "file_token": file_token or ""}).mappings().first()
    if not row:
        return None
    return _db_image_cache_url(str(row.get("cache_key") or cache_key))


def cached_public_image_url(engine: Any, url: str) -> Optional[str]:
    """Return a cached image-bed URL without downloading or uploading anything."""
    if not isinstance(url, str):
        return None
    source_url = url.strip()
    if not source_url:
        return None
    if _is_image_bed_url(source_url):
        return source_url
    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return None

    file_token = _feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url)
    if not file_token:
        return None
    return _lookup_cached_url(engine, source_url=source_url, file_token=file_token)


def cached_display_image_url(engine: Any, url: str) -> Optional[str]:
    """Return a cached public image-bed URL without downloading anything."""
    if not isinstance(url, str):
        return None
    source_url = url.strip()
    if not source_url:
        return None
    if _is_display_image_url(source_url):
        return source_url
    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return None

    file_token = _feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url)
    if not file_token:
        return None
    return _lookup_cached_display_url(engine, source_url=source_url, file_token=file_token)


def cached_image_bed_url(engine: Any, url: str) -> Optional[str]:
    """Return a public image-bed URL for frontend display; never return local /static cache."""
    if not isinstance(url, str):
        return None
    source_url = url.strip()
    if not source_url:
        return None
    if _is_image_bed_url(source_url):
        return source_url
    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return None

    file_token = _feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url)
    if not file_token:
        return None
    return _lookup_cached_image_bed_url(engine, source_url=source_url, file_token=file_token)


def cached_display_image_bed_url(engine: Any, url: str) -> Optional[str]:
    """Return an existing image-bed mapping only; never download or upload."""
    if not isinstance(url, str):
        return None
    source_url = url.strip()
    if not source_url:
        return None
    if _is_image_bed_url(source_url):
        return source_url

    explicit_file_token: Optional[str] = None
    if _is_internal_image_cache_url(source_url):
        source_url = _lookup_source_url_for_internal_cache(engine, source_url) or source_url
    elif _is_db_image_cache_url(source_url):
        source_url, explicit_file_token = _lookup_source_for_db_cache(engine, source_url)
        if not source_url:
            return None

    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return None
    file_token = explicit_file_token or (_feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url))
    if not file_token:
        return None
    return _lookup_cached_image_bed_url(engine, source_url=source_url, file_token=file_token)


def ensure_db_cached_image_url(
    engine: Any,
    url: str,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> str:
    """Mirror an image into the listing DB and return a stable backend cache URL."""
    if not isinstance(url, str):
        return url
    source_url = url.strip()
    if not source_url:
        return url
    if _is_db_image_cache_url(source_url) or _is_image_bed_url(source_url):
        return source_url
    if _is_internal_image_cache_url(source_url):
        source_url = _lookup_source_url_for_internal_cache(engine, source_url) or source_url

    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return source_url

    file_token = _feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url)
    if not file_token:
        raise RuntimeError("无法生成图片缓存 token")

    cached = _lookup_db_cached_image_url(engine, source_url=source_url, file_token=file_token)
    if cached:
        return cached

    if is_feishu:
        content_type, buf = fsl.download_image(source_url)
    else:
        from listing.services import image_proxy
        content_type, buf = image_proxy.load_public_image_for_download(source_url)

    image_md5 = hashlib.md5(buf).hexdigest()
    ext = _content_extension(content_type, source_url)
    cache_key = _cache_key_for_source(source_url, file_token)
    filename = f"{awu._safe_filename(sku or file_token or 'listing-image')}-{image_md5[:12]}{ext}"
    sql = text(f"""
        INSERT INTO {FS_IMAGE_CACHE_TABLE}
            (cache_key, file_token, sku, image_kind, source_url, content_type,
             file_name, file_size, image_md5, image_blob, last_accessed_at)
        VALUES
            (:cache_key, :file_token, :sku, :image_kind, :source_url, :content_type,
             :file_name, :file_size, :image_md5, :image_blob, NOW())
        ON DUPLICATE KEY UPDATE
            file_token = COALESCE(VALUES(file_token), file_token),
            sku = COALESCE(VALUES(sku), sku),
            image_kind = COALESCE(VALUES(image_kind), image_kind),
            source_url = VALUES(source_url),
            content_type = VALUES(content_type),
            file_name = VALUES(file_name),
            file_size = VALUES(file_size),
            image_md5 = VALUES(image_md5),
            image_blob = VALUES(image_blob),
            last_accessed_at = NOW()
    """)
    with engine.begin() as conn:
        conn.execute(sql, {
            "cache_key": cache_key,
            "file_token": file_token,
            "sku": sku,
            "image_kind": image_kind,
            "source_url": source_url,
            "content_type": content_type,
            "file_name": filename,
            "file_size": len(buf),
            "image_md5": image_md5,
            "image_blob": buf,
        })
    return _db_image_cache_url(cache_key)


def get_db_cached_image(engine: Any, cache_key: str) -> Optional[Dict[str, Any]]:
    ensure_db_image_cache_table(engine)
    sql = text(f"""
        SELECT cache_key, file_token, source_url, content_type, file_name, file_size, image_blob
        FROM {FS_IMAGE_CACHE_TABLE}
        WHERE cache_key = :cache_key
        LIMIT 1
    """)
    with engine.begin() as conn:
        row = conn.execute(sql, {"cache_key": cache_key}).mappings().first()
        if row:
            conn.execute(
                text(f"UPDATE {FS_IMAGE_CACHE_TABLE} SET last_accessed_at = NOW() WHERE cache_key = :cache_key"),
                {"cache_key": cache_key},
            )
    return dict(row) if row else None


def ensure_display_image_url(
    engine: Any,
    url: str,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> str:
    """Return a display URL. Frontend display must use image-bed URLs only."""
    source_url = url
    if _is_internal_image_cache_url(source_url):
        source_url = _lookup_source_url_for_internal_cache(engine, source_url) or source_url
    return ensure_public_image_url(engine, source_url, sku=sku, image_kind=image_kind)


def rewrite_image_field_with_cached_urls(engine: Any, value: Any) -> tuple[List[str], int]:
    """Rewrite an fs_data image field using existing fs_image_uploads cache only."""
    converted = 0
    result: List[str] = []
    for url in collect_image_urls(value):
        cached = cached_display_image_url(engine, url)
        if cached:
            if cached != url:
                converted += 1
            result.append(cached)
        else:
            result.append(url)
    return result, converted


def rewrite_image_field_with_image_bed_urls(
    engine: Any,
    value: Any,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> tuple[List[str], int]:
    """Rewrite an fs_data image field using image-bed or internal DB cache URLs."""
    converted = 0
    result: List[str] = []
    for url in collect_image_urls(value):
        if not url:
            continue
        display_url = ensure_display_image_url(engine, url, sku=sku, image_kind=image_kind)
        if display_url != url:
            converted += 1
        result.append(display_url)
    return result, converted


def _record_conversion(
    engine: Any,
    *,
    source_url: str,
    file_token: str,
    sku: Optional[str],
    image_kind: Optional[str],
    imgbed_url: Optional[str],
    status: str,
    error_msg: Optional[str] = None,
    file_name: Optional[str] = None,
    file_size: Optional[int] = None,
    content_type: Optional[str] = None,
    image_md5: Optional[str] = None,
) -> None:
    sql = text(f"""
        INSERT INTO {FS_IMAGE_TABLE}
            (file_token, sku, image_kind, source_url, imgbed_url, status, error_msg,
             file_name, file_size, content_type, image_md5, attempt_count, uploaded_at)
        VALUES
            (:file_token, :sku, :image_kind, :source_url, :imgbed_url, :status, :error_msg,
             :file_name, :file_size, :content_type, :image_md5, 1,
             CASE WHEN :status = 'success' THEN NOW() ELSE NULL END)
        ON DUPLICATE KEY UPDATE
            sku = COALESCE(VALUES(sku), sku),
            image_kind = COALESCE(VALUES(image_kind), image_kind),
            source_url = VALUES(source_url),
            imgbed_url = COALESCE(VALUES(imgbed_url), imgbed_url),
            status = VALUES(status),
            error_msg = VALUES(error_msg),
            file_name = COALESCE(VALUES(file_name), file_name),
            file_size = COALESCE(VALUES(file_size), file_size),
            content_type = COALESCE(VALUES(content_type), content_type),
            image_md5 = COALESCE(VALUES(image_md5), image_md5),
            attempt_count = attempt_count + 1,
            uploaded_at = CASE WHEN VALUES(status) = 'success' THEN NOW() ELSE uploaded_at END
    """)
    params = {
        "file_token": file_token,
        "sku": sku,
        "image_kind": image_kind,
        "source_url": source_url,
        "imgbed_url": imgbed_url,
        "status": status,
        "error_msg": error_msg,
        "file_name": file_name,
        "file_size": file_size,
        "content_type": content_type,
        "image_md5": image_md5,
    }
    with engine.begin() as conn:
        conn.execute(sql, params)


def _internal_cache_root() -> Path:
    root = Path(__file__).resolve().parents[2] / "static" / "listing-image-cache"
    root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_internal_image_url(
    engine: Any,
    url: str,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
    feishu_record_id: Optional[str] = None,
    feishu_field_id: Optional[str] = None,
) -> str:
    """Mirror an image to backend/static and return its /static URL."""
    if not isinstance(url, str):
        return url
    source_url = url.strip()
    if not source_url:
        return url
    if _is_display_image_url(source_url):
        return source_url
    is_feishu = fsl._is_allowed_feishu_image_url(source_url)
    if not is_feishu and not _is_public_http_url(source_url):
        return source_url

    file_token = _feishu_file_token(source_url) if is_feishu else _generic_url_token(source_url)
    if not file_token:
        raise RuntimeError("无法生成图片缓存 token")

    cached = _lookup_cached_display_url(engine, source_url=source_url, file_token=file_token)
    if cached:
        return cached

    try:
        if is_feishu:
            download_url = _feishu_media_download_url(
                file_token,
                record_id=feishu_record_id,
                field_id=feishu_field_id,
            )
            content_type, buf = fsl.download_image(download_url)
        else:
            from listing.services import image_proxy
            content_type, buf = image_proxy.load_public_image_for_download(source_url)

        image_md5 = hashlib.md5(buf).hexdigest()
        ext = _content_extension(content_type, source_url)
        token_hash = hashlib.md5(file_token.encode("utf-8")).hexdigest()
        safe_token = awu._safe_filename(file_token)[:80]
        filename = f"{safe_token}-{image_md5[:12]}{ext}"
        rel_dir = Path(token_hash[:2]) / token_hash[2:4]
        target_dir = _internal_cache_root() / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / filename
        if not target.exists():
            target.write_bytes(buf)

        rel_url = f"{INTERNAL_IMAGE_CACHE_PREFIX}/{rel_dir.as_posix()}/{filename}"
        _record_conversion(
            engine,
            source_url=source_url,
            file_token=file_token,
            sku=sku,
            image_kind=image_kind,
            imgbed_url=rel_url,
            status="success",
            file_name=filename,
            file_size=len(buf),
            content_type=content_type,
            image_md5=image_md5,
        )
        return rel_url
    except Exception as exc:
        try:
            _record_conversion(
                engine,
                source_url=source_url,
                file_token=file_token,
                sku=sku,
                image_kind=image_kind,
                imgbed_url=None,
                status="failed",
                error_msg=str(exc)[:2000],
            )
        except Exception:
            pass
        raise


def ensure_internal_image_field_urls(
    engine: Any,
    value: Any,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
    feishu_record_id: Optional[str] = None,
    feishu_field_id: Optional[str] = None,
) -> tuple[List[str], int, int]:
    converted = 0
    failed = 0
    result: List[str] = []
    for url in collect_image_urls(value):
        try:
            local_url = ensure_internal_image_url(
                engine,
                url,
                sku=sku,
                image_kind=image_kind,
                feishu_record_id=feishu_record_id,
                feishu_field_id=feishu_field_id,
            )
        except Exception:
            failed += 1
            local_url = url
        if local_url != url:
            converted += 1
        result.append(local_url)
    return result, converted, failed


def ensure_public_image_url(
    engine: Any, url: str, *, sku: Optional[str] = None, image_kind: Optional[str] = None,
) -> str:
    """Prepare a backed-up COS/CDN URL for website, ERP or Amazon product images."""
    if not isinstance(url, str) or not url.strip():
        return url
    from listing.services import image_cos
    source = url.strip()
    target = image_cos.prepare_url(engine, source, sku=sku,
        context={"sku": sku, "role": image_kind, "operation": "product_prepare"})
    if engine is not None and target != source:
        token = _feishu_file_token(source) or _generic_url_token(source)
        _record_conversion(engine, source_url=source, file_token=token, sku=sku,
                           image_kind=image_kind, imgbed_url=target, status="success")
    return target


def ensure_public_image_urls(
    engine: Any,
    value: Any,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> tuple[List[str], int]:
    """Convert every URL extracted from an image field to a public image-bed URL."""
    converted = 0
    result: List[str] = []
    for url in collect_image_urls(value):
        public_url = ensure_public_image_url(engine, url, sku=sku, image_kind=image_kind)
        if public_url != url:
            converted += 1
        result.append(public_url)
    return result, converted


_FINAL_URL_CACHE: Dict[str, str] = {}
_VERIFIED_BED_ALTERNATIVES: Dict[str, str] = {}


def repair_ssl_image_urls(attributes: Dict[str, Any]) -> tuple[Dict[str, Any], int]:
    """Use an alternate CDN only after verifying identical public image bytes."""
    from listing.services import image_proxy
    import requests
    result = copy.deepcopy(attributes)
    converted = 0
    for name, values in result.items():
        if not _is_image_attr(name) or not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict):
                continue
            source = str(item.get("media_location") or "")
            parsed = urlparse(source)
            if (parsed.scheme != "https" or parsed.hostname != "pic.imgdd.cc"
                    or parsed.username or parsed.password or parsed.query or parsed.fragment
                    or not parsed.path.startswith("/i/")):
                continue
            target = _VERIFIED_BED_ALTERNATIVES.get(source)
            if not target:
                try:
                    alternate = "https://pic1.imgdb.cn" + parsed.path
                    response = requests.head(alternate, timeout=8, allow_redirects=False)
                    target = response.headers.get("Location", "") if response.status_code in (301, 302, 303, 307, 308) else ""
                    final = urlparse(target)
                    if (final.scheme != "https" or not (final.hostname or "").endswith(".bcebos.com")
                            or final.username or final.password or final.query or final.fragment):
                        continue
                    _, original = image_proxy.load_public_image_for_download(source)
                    _, mirrored = image_proxy.load_public_image_for_download(target)
                    if not original or original != mirrored:
                        continue
                    _VERIFIED_BED_ALTERNATIVES[source] = target
                except Exception:
                    continue
            item["media_location"] = target
            converted += 1
    return result, converted


def resolve_final_image_url(url: str, *, timeout: float = 6.0) -> str:
    """See the collaboration README for environment and data scope."""
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return url
    if u in _FINAL_URL_CACHE:
        return _FINAL_URL_CACHE[u]
    final = u
    hdrs = {"User-Agent": "Mozilla/5.0"}
    try:
        import requests
        try:
            r = requests.head(u, allow_redirects=True, timeout=timeout, headers=hdrs)
            
            if r.status_code >= 400 or (r.url == u and r.status_code == 405):
                raise RuntimeError("head-inconclusive")
            if r.url and r.url.startswith(("http://", "https://")):
                final = r.url
        except Exception:
            r = requests.get(u, allow_redirects=True, timeout=timeout, headers=hdrs, stream=True)
            if r.status_code < 400 and r.url and r.url.startswith(("http://", "https://")):
                final = r.url
            r.close()
    except Exception as exc:
        print(f"[image-cdn] resolve final url skipped ({str(exc)[:60]}): {u[:80]}")
        final = u
    _FINAL_URL_CACHE[u] = final
    if final != u:
        print(f"[image-cdn] 302 直链化 {u[:60]} -> {final[:60]}")
    return final


def rewrite_image_urls(
    engine: Any, attributes: Dict[str, Any], *, sku: Optional[str] = None,
) -> tuple[Dict[str, Any], int]:
    """All image values use COS; other attributes and caller input remain intact."""
    from listing.services import image_cos
    converted = 0
    memo = {}
    def visit(value, role):
        nonlocal converted
        if isinstance(value, str):
            source = value.strip()
            if not source.startswith(("http://", "https://", "/static/", "/api/")):
                return value
            key = source, role
            if key not in memo:
                memo[key] = image_cos.prepare_url(engine, source, sku=sku,
                    context={"sku": sku, "role": role, "operation": "spapi_prepare"})
            converted += int(memo[key] != value)
            return memo[key]
        if isinstance(value, list):
            return [visit(item, role) for item in value]
        if isinstance(value, dict):
            return {key: visit(item, role) for key, item in value.items()}
        return value
    return {name: visit(value, name) if _is_image_attr(name) else copy.deepcopy(value)
            for name, value in (attributes or {}).items()}, converted


def rewrite_feishu_image_urls(
    engine: Any,
    attributes: Dict[str, Any],
    *,
    sku: Optional[str] = None,
) -> tuple[Dict[str, Any], int]:
    """向后兼容旧调用名:现在会改写所有图片 URL。"""
    return rewrite_image_urls(engine, attributes, sku=sku)







_CONTENT_BED_COLUMN_READY = False

_EXT_CONTENT_TYPE = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif",
}


def _guess_content_type_from_name(name: str) -> str:
    return _EXT_CONTENT_TYPE.get(Path(name).suffix.lower(), "image/jpeg")


def _local_static_path(rel_url: str) -> Optional[Path]:
    """`/static/listing-image-cache/ab/cd/x.jpg` → 本地文件路径(存在才返回)。"""
    prefix = f"{INTERNAL_IMAGE_CACHE_PREFIX}/"
    if not isinstance(rel_url, str) or not rel_url.startswith(prefix):
        return None
    rel = rel_url[len(prefix):].lstrip("/")
    if not rel:
        return None
    root = _internal_cache_root().resolve()
    try:
        p = (root / unquote(rel)).resolve()
        return p if p.is_relative_to(root) and p.is_file() else None
    except Exception:
        return None


def _read_local_cached_bytes(
    engine: Any, *, file_token: str, source_url: str
) -> Optional[tuple[str, bytes]]:
    """从本地 /static 缓存读图片字节(避免重新打飞书)。找不到返回 None。"""
    sql = text(f"""
        SELECT imgbed_url FROM {FS_IMAGE_TABLE}
        WHERE status = 'success' AND imgbed_url LIKE :pat
          AND (file_token = :ft OR source_url = :su)
        ORDER BY updated_at DESC, id DESC
        LIMIT 5
    """)
    with engine.connect() as conn:
        rows = conn.execute(
            sql,
            {"pat": f"{INTERNAL_IMAGE_CACHE_PREFIX}/%", "ft": file_token, "su": source_url},
        ).mappings().all()
    for row in rows:
        p = _local_static_path(str((row or {}).get("imgbed_url") or ""))
        if not p:
            continue
        try:
            buf = p.read_bytes()
        except Exception:
            continue
        if buf:
            return _guess_content_type_from_name(p.name), buf
    return None


def feishu_url_to_image_bed(
    engine: Any, url: str, *, sku: Optional[str] = None,
    image_kind: str = "content_images", prefer_local: bool = True,
) -> Optional[str]:
    """Compatibility entry point for bounded migration to the shared COS channel."""
    try:
        return ensure_public_image_url(engine, url, sku=sku, image_kind=image_kind)
    except Exception:
        return None


def convert_content_images_to_bed(
    engine: Any,
    content_images: Any,
    *,
    sku: Optional[str] = None,
    prefer_local: bool = True,
) -> tuple[List[str], int, int]:
    """把 content_images 字段里的每张图转成图床外链。

    返回 (bed_urls, n_converted, n_failed)。转换失败的图保留原 URL(不丢图)。
    """
    converted = 0
    failed = 0
    out: List[str] = []
    for u in collect_image_urls(content_images):
        from listing.services.image_cos import is_cos_url
        if is_cos_url(u):
            out.append(u)
            continue
        bed = feishu_url_to_image_bed(engine, u, sku=sku, image_kind="content_images", prefer_local=prefer_local)
        if bed:
            out.append(bed)
            converted += 1
        else:
            out.append(u)
            failed += 1
    return out, converted, failed


def ensure_content_images_bed_column(engine: Any) -> None:
    """幂等给 fs_data 加 content_images_bed 列(图片内容的图床外链 JSON 数组)。"""
    global _CONTENT_BED_COLUMN_READY
    if _CONTENT_BED_COLUMN_READY:
        return
    with engine.begin() as conn:
        cols = conn.execute(
            text("""
                SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = :tbl
                  AND COLUMN_NAME = 'content_images_bed'
            """),
            {"tbl": FS_DATA_TABLE},
        ).fetchall()
        if not cols:
            conn.execute(text(
                f"ALTER TABLE {FS_DATA_TABLE} "
                f"ADD COLUMN content_images_bed LONGTEXT NULL "
                f"COMMENT '图片内容→图床外链(JSON数组),前端展示直读' AFTER content_images"
            ))
    _CONTENT_BED_COLUMN_READY = True
