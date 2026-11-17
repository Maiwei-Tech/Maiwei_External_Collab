"""Persistent local copies of public product/warehouse images, separate from COS.

Private Todo/Suggestion/Supply Chain attachments must keep their own ACL readers.
The source index and generated previews live outside the public static mount.
"""
from functools import lru_cache
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

BACKEND_DIR = Path(__file__).resolve().parent
IMAGE_ROOT = BACKEND_DIR / "static" / "product-images"
INDEX_ROOT = BACKEND_DIR / "artwork_uploads" / ".display-index"
URL_PREFIX = "/static/product-images/"
_PRODUCT_PATH_RE = re.compile(r"^/static/product-images/([a-f0-9]{2})/([a-f0-9]{2})/([a-f0-9]{64})\.(jpg|png|webp|gif)$")
MAX_BYTES = 200 * 1024 * 1024
MAX_PIXELS = 50_000_000
FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
           "WEBP": ("webp", "image/webp"), "GIF": ("gif", "image/gif")}
_preview_slots = threading.BoundedSemaphore(2)


def _image_info(stream):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(stream) as image:
                if image.format not in FORMATS or image.width * image.height > MAX_PIXELS:
                    raise ValueError()
                result = (*FORMATS[image.format], image.width, image.height)
                image.verify()
                return result
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValueError("请上传有效的 JPG、PNG、WebP 或 GIF 图片，像素总数不超过5000万") from None


def _write_atomic(path, content, *, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="image-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            if mode is not None and os.name == "posix":
                os.fchmod(handle.fileno(), mode)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _public_image_directories(digest):
    
    
    root = IMAGE_ROOT.resolve()
    root.mkdir(parents=True, exist_ok=True)
    for directory in (root, root / digest[:2], root / digest[:2] / digest[2:4]):
        if directory.is_symlink():
            raise ValueError("公开图片目录不能使用分片软链接")
        directory.mkdir(exist_ok=True)
        if os.name == "posix":
            descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o755:
                    os.fchmod(descriptor, 0o755)
            finally:
                os.close(descriptor)


def save_public_image(content, *, max_bytes=MAX_BYTES):
    """Validate actual bytes and preserve them unchanged under their SHA-256."""
    if not content or len(content) > max_bytes:
        raise ValueError(f"图片不能为空且不能超过{max_bytes // (1024 * 1024)}MB")
    ext, mime, width, height = _image_info(BytesIO(content))
    digest = hashlib.sha256(content).hexdigest()
    _public_image_directories(digest)
    path = IMAGE_ROOT / digest[:2] / digest[2:4] / f"{digest}.{ext}"
    good_existing = False
    if path.is_file() and not path.is_symlink():
        existing = path.stat()
        good_existing = (existing.st_nlink == 1 and existing.st_size == len(content)
                         and (os.name != "posix" or stat.S_IMODE(existing.st_mode) == 0o644)
                         and _file_sha256(path, existing.st_mtime_ns, existing.st_size) == digest)
    if not good_existing:
        
        
        _write_atomic(path, content, mode=0o644)
    return {"url": URL_PREFIX + path.relative_to(IMAGE_ROOT).as_posix(), "path": path.resolve(),
            "sha256": digest, "mime": mime, "size": len(content), "width": width, "height": height}


@lru_cache(maxsize=512)
def _file_sha256(path, modified, size):
    with _preview_slots, path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _allowed_roots():
    from config import config
    archive = Path(((config.get("listing") or {}).get("artwork") or {}).get("upload_root") or "artwork_uploads")
    if not archive.is_absolute():
        archive = BACKEND_DIR / archive
    return (IMAGE_ROOT.resolve(), (BACKEND_DIR / "artwork_uploads").resolve(), archive.resolve(),
            (BACKEND_DIR / "static" / "prompt-gen").resolve())


def trusted_path(value):
    """Only existing raster files inside configured image stores, never arbitrary DB paths."""
    try:
        path = Path(value)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        path = path.resolve(strict=True)
        private_warehouse = (BACKEND_DIR / "artwork_uploads" / ".private-warehouse-images").resolve()
        if path.is_relative_to(private_warehouse):
            return None
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif"} or not path.is_file():
            return None
        return path if any(path.is_relative_to(root) for root in _allowed_roots()) else None
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def _index_path(url):
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return INDEX_ROOT / "sources" / key[:2] / f"{key}.json"


def remember_source(url, path, *, md5=None, kind="original"):
    """Register a trusted existing backup without decoding/copying the original on list reads."""
    source = trusted_path(path)
    if not url or source is None:
        return False
    target = _index_path(url)
    if kind not in {"original", "remote_snapshot"}:
        raise ValueError("invalid image source kind")
    if kind == "remote_snapshot" and find_source(url, verify=True, original_only=True) is not None:
        return True  
    value = {"path": str(source), "md5": md5, "kind": kind}
    try:
        if target.is_file() and target.read_text(encoding="utf-8") == json.dumps(value):
            return True
        _write_atomic(target, json.dumps(value).encode("utf-8"))
        return True
    except OSError:
        import logging
        logging.getLogger(__name__).warning("local_image.source_index_write_failed", exc_info=True)
        return False


def absolute_public_url(url):
    """Only expand our own public image prefix for ERP/exports, never arbitrary paths."""
    if not isinstance(url, str) or not url.startswith(URL_PREFIX):
        return url
    from config import config
    from urllib.parse import urlsplit
    origin = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请配置 app.portal_base_url 后再向外部系统提交本地图片")
    return origin + url


def local_product_url_regexp():
    """Controlled local asset URL pattern, shared by Python and MySQL readers."""
    from config import config
    from urllib.parse import urlsplit
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    parsed = urlsplit(base)
    prefix = "/static/product-images/"
    
    literal = lambda value: "".join(ch if ch.isalnum() or ch in "/:_-" else f"[{ch}]" for ch in value)
    origins = [literal(prefix)]
    if (parsed.scheme in {"http", "https"} and parsed.hostname
            and re.fullmatch(r"[A-Za-z0-9.:-]+", parsed.netloc)
            and not (parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment)):
        origins.append(literal(base + prefix))
    return "^(" + "|".join(origins) + ")[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{64}[.](jpg|png|webp|gif)$"


def is_local_product_url(url):
    return isinstance(url, str) and re.fullmatch(local_product_url_regexp(), url) is not None


def local_product_path(url, *, verify=False):
    from urllib.parse import urlsplit
    if not is_local_product_url(url):
        return None
    path = urlsplit(url).path
    match = _PRODUCT_PATH_RE.fullmatch(path)
    if not match or match[1] != match[3][:2] or match[2] != match[3][2:4]:
        return None
    candidate = IMAGE_ROOT / path.removeprefix(URL_PREFIX)
    try:
        resolved = candidate.resolve(strict=True)
        if resolved.is_relative_to(IMAGE_ROOT.resolve()) and resolved.is_file():
            if verify:
                stat = resolved.stat()
                if stat.st_size > MAX_BYTES or _file_sha256(resolved, stat.st_mtime_ns, stat.st_size) != match[3]:
                    return None
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def read_local_product_image(url, *, max_bytes=MAX_BYTES):
    path = local_product_path(url)
    if path is None:
        raise ValueError("本地图片不存在")
    if path.stat().st_size > max_bytes:
        raise ValueError("本地图片超过读取上限")
    with path.open("rb") as handle:
        content = handle.read(max_bytes + 1)
    if len(content) > max_bytes or hashlib.sha256(content).hexdigest() != path.stem:
        raise ValueError("本地图片大小或哈希校验失败")
    _, mime, _, _ = image_info(path)
    return mime, content


@lru_cache(maxsize=512)
def _file_md5(path, modified, size):
    if size > MAX_BYTES:
        raise ValueError("图片文件过大")
    with _preview_slots, path.open("rb") as handle:
        return hashlib.file_digest(handle, "md5").hexdigest()


def find_source(url, *, verify=False, original_only=False):
    try:
        with _index_path(url).open(encoding="utf-8") as handle:
            value = json.loads(handle.read(4096))
        if not isinstance(value, dict):
            return None
        if original_only and value.get("kind", "original") != "original":
            return None
        path = trusted_path(value.get("path"))
        if path is not None and verify and value.get("md5"):
            stat = path.stat()
            if _file_md5(path, stat.st_mtime_ns, stat.st_size) != value["md5"]:
                return None
        return path
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=512)
def _file_info(path, modified, size):
    if size > MAX_BYTES:
        raise ValueError("图片文件过大")
    return _image_info(path)


def image_info(path):
    stat = path.stat()
    return _file_info(path, stat.st_mtime_ns, stat.st_size)


def thumbnail(path):
    """A bounded, EXIF-correct preview; the original bytes remain untouched."""
    path = trusted_path(path)
    if path is None:
        raise ValueError("图片文件不存在")
    stat = path.stat()
    key = hashlib.sha256(f"{path}:{stat.st_mtime_ns}:{stat.st_size}:thumb-v1".encode()).hexdigest()
    target = INDEX_ROOT / "thumbnails" / key[:2] / f"{key}.jpg"
    with _preview_slots:
        if target.is_file():
            return target
        image_info(path)
        with Image.open(path) as image:
            image.draft("RGB", (384, 384))
            image = ImageOps.exif_transpose(image)
            image.thumbnail((384, 384), Image.Resampling.LANCZOS)
            rgba = image.convert("RGBA")
            background = Image.new("RGB", image.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            background.save(output, format="JPEG", quality=82, optimize=True)
        _write_atomic(target, output.getvalue())
    return target
