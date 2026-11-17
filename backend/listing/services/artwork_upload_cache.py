"""Persist failed artwork submissions without changing artwork or performance data."""
from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import os
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from config import config


_ROOT_ENV = "LISTING_ARTWORK_FAILURE_CACHE_ROOT"
_SENSITIVE_KEY = re.compile(r"token|password|secret|authorization|cookie|api[_-]?key|credential", re.I)
_BED_HOSTS = ("superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn")
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_OMIT = object()


def cache_root() -> Path:
    raw = os.environ.get(_ROOT_ENV)
    if raw is None:
        raw = (((config.get("listing") or {}).get("artwork") or {}).get("failure_cache_root") or "")
    raw = str(raw).strip()
    if not raw:
        raise ValueError("美工图片缓存目录未配置")
    if os.name != "nt" and PureWindowsPath(raw).drive:
        raise ValueError("Linux 必须配置已挂载的美工图片缓存路径")
    root = Path(raw)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("美工图片缓存目录不存在或不可访问")
    return root.resolve(strict=True)


def _safe_metadata(value, *, depth=0):
    """Keep JSON metadata, excluding credentials, binary payloads and objects."""
    if depth > 8:
        return _OMIT
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else _OMIT
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or _SENSITIVE_KEY.search(key) or key.lower() == "auth":
                continue
            cleaned = _safe_metadata(item, depth=depth + 1)
            if cleaned is not _OMIT:
                result[key] = cleaned
        return result
    if isinstance(value, (list, tuple)):
        return [cleaned for item in value if (cleaned := _safe_metadata(item, depth=depth + 1)) is not _OMIT]
    return _OMIT


def _public_image_url(value):
    if not isinstance(value, str):
        return None
    from listing.services.image_cos import is_cos_url
    if is_cos_url(value):
        return value
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment
                or not any(host == suffix or host.endswith("." + suffix) for suffix in _BED_HOSTS)
                or any(_SENSITIVE_KEY.search(key) for key, _ in parse_qsl(parsed.query))):
            return None
    except ValueError:
        return None
    return value


def _file_entry(file):
    if not isinstance(file, dict):
        return None
    name, data = file.get("filename"), file.get("buf")
    if (not isinstance(name, str) or not name.strip() or any(ord(c) < 32 for c in name)
            or not isinstance(data, (bytes, bytearray)) or not data):
        return None
    basename = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if basename in {"", ".", ".."}:
        return None
    safe_name = re.sub(r'[<>:"/\\|?*]', "_", basename).rstrip(". ")[:160]
    if not safe_name:
        return None
    mime = file.get("mime_type") or "application/octet-stream"
    if not isinstance(mime, str) or any(ord(c) < 32 for c in mime):
        return None
    if not mime.lower().startswith("image/"):
        if Path(basename).suffix.lower() not in _IMAGE_EXTENSIONS:
            return None
        mime = mimetypes.guess_type(basename)[0] or "application/octet-stream"
    return name, safe_name, bytes(data), mime


def _write_file(path: Path, content: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _manifest_path(path) -> Path:
    root = cache_root()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    if (candidate.name != "manifest.json"
            or not re.fullmatch(r"artwork-[0-9a-f]{32}", candidate.parent.name)
            or candidate.parent.is_symlink() or candidate.is_symlink()
            or candidate.parent.parent.resolve(strict=True) != root):
        raise ValueError("美工图片缓存清单路径无效")
    return candidate


def _validate_manifest(path: Path, manifest) -> dict:
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or manifest.get("cache_batch_id") != path.parent.name.removeprefix("artwork-")
            or not isinstance(manifest.get("sku"), str) or not manifest["sku"].strip()
            or not isinstance(manifest.get("metadata"), dict)
            or not isinstance(manifest.get("files"), list) or not manifest["files"]):
        raise ValueError("美工图片缓存清单内容无效")
    seen = set()
    for record in manifest["files"]:
        if not isinstance(record, dict):
            raise ValueError("美工图片缓存文件记录无效")
        relative = record.get("cache_file")
        if (not isinstance(relative, str) or "\\" in relative
                or PurePosixPath(relative).is_absolute() or ".." in PurePosixPath(relative).parts
                or len(PurePosixPath(relative).parts) != 2
                or PurePosixPath(relative).parts[0] != path.parent.name or relative in seen
                or not isinstance(record.get("filename"), str) or not record["filename"]
                or not isinstance(record.get("mime_type"), str)
                or type(record.get("size")) is not int or record["size"] <= 0
                or not isinstance(record.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])):
            raise ValueError("美工图片缓存文件记录无效")
        seen.add(relative)
    return manifest


def load_batch(path) -> dict:
    path = _manifest_path(path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    return _validate_manifest(path, manifest)


def write_manifest(path, manifest) -> None:
    """Replace a validated batch manifest without exposing a partial JSON file."""
    path = _manifest_path(path)
    _validate_manifest(path, manifest)
    
    
    temporary = path.parent / ("manifest-" + uuid4().hex + ".tmp")
    _write_file(temporary, json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))
    os.replace(temporary, path)


def load_files(path, manifest) -> list[dict]:
    """Restore input files only when every stored byte matches the batch ledger."""
    path = _manifest_path(path)
    _validate_manifest(path, manifest)
    root = cache_root()
    files = []
    for record in manifest["files"]:
        target = root / record["cache_file"]
        if target.is_symlink() or target.resolve(strict=True).parent != path.parent.resolve(strict=True):
            raise ValueError("美工图片缓存文件路径无效")
        data = target.read_bytes()
        if len(data) != record["size"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
            raise ValueError("美工图片缓存文件校验失败")
        files.append({"filename": record["filename"], "mime_type": record["mime_type"], "buf": data})
    return files


def _utc_timestamp(value) -> float:
    if not isinstance(value, str):
        raise ValueError("美工图片缓存重试时间无效")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        raise ValueError("美工图片缓存重试时间无效") from None
    if parsed.tzinfo is None:
        raise ValueError("美工图片缓存重试时间缺少时区")
    return parsed.timestamp()


def iter_pending_batches(limit=5):
    """Yield due pending/retry/running batches, including interrupted workers."""
    if type(limit) is not int or limit <= 0:
        return
    now = datetime.now(timezone.utc).timestamp()
    pending = []
    for path in cache_root().glob("artwork-*/manifest.json"):
        try:
            manifest = load_batch(path)
            if manifest.get("status") not in {"pending", "retry_wait", "running"}:
                continue
            due = _utc_timestamp(manifest.get("next_attempt_at") or manifest.get("created_at"))
            created = _utc_timestamp(manifest.get("created_at"))
        except (ValueError, OSError):
            continue
        if due <= now:
            pending.append((due, created, path))
    for _, _, path in sorted(pending)[:limit]:
        yield path


def save_pending_upload(*, sku, files, items, metadata) -> dict:
    """Save a complete batch; only an atomic manifest marks it as cached.

    Returned paths are relative to the configured existing root. Incomplete
    directories have no manifest and must never be treated as pending uploads.
    """
    if not isinstance(sku, str) or not sku.strip():
        raise ValueError("待缓存图片缺少 SKU")
    entries = []
    for index, file in enumerate(files or []):
        entry = _file_entry(file)
        item = items[index] if items and index < len(items) else None
        if entry is None or (isinstance(item, dict) and item.get("error") and not item.get("image_bed_pending")):
            raise ValueError("本批次包含无效图片，未完整缓存")
        entries.append((index, entry))
    if not entries:
        raise ValueError("没有可缓存的有效图片")
    root = cache_root()
    batch_id = uuid4().hex
    directory = "artwork-" + batch_id
    batch = root / directory
    batch.mkdir()
    records = []
    for index, (name, safe_name, data, mime) in entries:
        relative = f"{directory}/{index + 1:05d}_{safe_name}"
        _write_file(root / relative, data)
        record = {
            "filename": name,
            "cache_file": relative,
            "order": index,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "mime_type": mime,
        }
        item = items[index] if items and index < len(items) else None
        url = _public_image_url(item.get("superbed_url")) if isinstance(item, dict) else None
        if url:
            record["superbed_url"] = url
        records.append(record)
    cleaned_metadata = _safe_metadata(metadata)
    created_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        "version": 1,
        "status": "pending",
        "attempts": 0,
        "cache_batch_id": batch_id,
        "sku": sku.strip(),
        "created_at": created_at,
        "next_attempt_at": created_at,
        "metadata": cleaned_metadata if isinstance(cleaned_metadata, dict) else {},
        "files": records,
    }
    write_manifest(batch / "manifest.json", manifest)
    return {
        "cache_batch_id": batch_id,
        "cache_directory": directory,
        "cached": len(records),
        "cached_items": [{"filename": row["filename"], "cache_file": row["cache_file"]} for row in records],
    }
