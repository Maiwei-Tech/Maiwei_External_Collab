"""Private historical warehouse image copies, addressed through current business ACLs."""
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlsplit

from fastapi import HTTPException, Response

from auth.utils import is_admin
from local_image_store import _image_info
from purchase_warehouse.image_inventory import SOURCES, extract_references
from portal.menu_access import require_menu

CACHE_ROOT = Path(__file__).resolve().parents[1] / "artwork_uploads" / ".private-warehouse-images"
MAX_BYTES = 20 * 1024 * 1024
_FORMATS = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif"}
_warehouse_access = require_menu("warehouse")


def _url_key(url):
    if not isinstance(url, str) or not 1 <= len(url) <= 2048:
        raise ValueError("invalid warehouse image URL")
    parsed = urlsplit(url)
    if not ((parsed.scheme in {"http", "https"} and parsed.hostname
             and parsed.username is None and parsed.password is None)
            or (url.startswith("/static/product-images/") and not parsed.query and not parsed.fragment)):
        raise ValueError("invalid warehouse image URL")
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _directory(path):
    
    CACHE_ROOT.parent.mkdir(parents=True, exist_ok=True)
    current = CACHE_ROOT
    for part in ("", *path.relative_to(CACHE_ROOT).parts):
        current = current / part
        if current.is_symlink():
            raise ValueError("private image directory cannot be a symlink")
        current.mkdir(exist_ok=True, mode=0o700)
        if os.name == "posix":
            descriptor = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(descriptor, 0o700)
            finally:
                os.close(descriptor)


def _write(path, content):
    _directory(path.parent)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            if os.name == "posix":
                os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read(relative, max_bytes):
    if os.name == "posix":
        directory = os.open(CACHE_ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                if stat.S_IMODE(os.fstat(directory).st_mode) != 0o700:
                    raise ValueError("private image directory permissions")
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            if stat.S_IMODE(os.fstat(directory).st_mode) != 0o700:
                raise ValueError("private image directory permissions")
            descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        handle = os.fdopen(descriptor, "rb")
    else:
        path = CACHE_ROOT
        for part in relative.parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("private image symlink")
        handle = path.open("rb")
    with handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > max_bytes
                or (os.name == "posix" and stat.S_IMODE(info.st_mode) != 0o600)):
            raise ValueError("invalid private image file")
        content = handle.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise ValueError("private image exceeds read limit")
        return content


def cache_image(source_url, content):
    """Migration API: preserve validated original bytes and a private URL mapping."""
    key = _url_key(source_url)
    if not isinstance(content, bytes) or not content or len(content) > MAX_BYTES:
        raise ValueError("warehouse image must be between 1 byte and 20MiB")
    extension, mime, _, _ = _image_info(BytesIO(content))
    digest = hashlib.sha256(content).hexdigest()
    metadata = {"sha256": digest, "size": len(content), "mime": mime, "extension": extension}
    _write(CACHE_ROOT / "objects" / digest[:2] / digest[2:4] / f"{digest}.{extension}", content)
    _write(CACHE_ROOT / "urls" / key[:2] / f"{key}.json", json.dumps(metadata).encode("utf-8"))
    return metadata


def read_cached_image(source_url):
    """Read only this private store; absence or failed proof is a cache miss."""
    try:
        key = _url_key(source_url)
        metadata = json.loads(_read(Path("urls") / key[:2] / f"{key}.json", 1024))
        digest, extension = metadata["sha256"], metadata["extension"]
        if (not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or extension not in _FORMATS or metadata["mime"] != _FORMATS[extension]
                or type(metadata["size"]) is not int or not 0 < metadata["size"] <= MAX_BYTES):
            return None
        content = _read(Path("objects") / digest[:2] / digest[2:4] / f"{digest}.{extension}", metadata["size"])
        if len(content) != metadata["size"] or hashlib.sha256(content).hexdigest() != digest:
            return None
        actual_extension, mime, _, _ = _image_info(BytesIO(content))
        return (mime, content) if actual_extension == extension else None
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return None


def reference_response(db, user, source, row_id, field, path):
    """Resolve a current row/column/JSON pointer, never a caller-supplied URL."""
    from purchase_warehouse.receiving.models import WarehousePackage
    from purchase_warehouse.qc.models import WarehouseQcUnit
    from purchase_warehouse.qc import service as qc_service
    from purchase_warehouse.exception_center.models import WarehouseException, WarehouseExceptionResolution
    from purchase_warehouse.exception_center.router import _can_decide, _scope
    from purchase_warehouse.models import PurchaseWarehouseFlowNode

    models = {"packages": WarehousePackage, "qc_units": WarehouseQcUnit,
              "exceptions": WarehouseException, "return_receipts": WarehouseExceptionResolution,
              "legacy_nodes": PurchaseWarehouseFlowNode}
    if source not in models or field not in SOURCES[source][1]:
        raise HTTPException(404, "图片引用不存在")
    if source in {"packages", "legacy_nodes"}:
        _warehouse_access(current_user=user, db=db)
    row = db.get(models[source], row_id)
    if row is None:
        raise HTTPException(404, "图片引用不存在")
    if source == "qc_units" and not (is_admin(user) or qc_service.unit_belongs_to(db, row, user)):
        raise HTTPException(403, "这单新品不归你确认，无法查看资料")
    if source == "exceptions" and _scope(db, user) != "all" and not _can_decide(row, user):
        raise HTTPException(403, "这张异常单不是指派给你的")
    
    references, _ = extract_references(source, {"id": row_id, field: getattr(row, field)})
    reference = next((ref for ref in references if ref["field"] == field and ref["path"] == path
                      and ref["ref_type"] == "url"), None)
    cached = read_cached_image(reference["source_url"]) if reference else None
    if cached is None:
        raise HTTPException(404, "本地图片尚未缓存")
    mime, content = cached
    return Response(content, media_type=mime,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
