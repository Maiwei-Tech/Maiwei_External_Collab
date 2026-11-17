"""
图片落盘工具 — 把前端传来的 base64 图存到 backend/static/prompt-gen/yyyy/mm/{uuid}.{ext}。

异常:
- BAD_BASE64:base64 解不开
- TOO_LARGE:图片字节数 > 5 MB
- BAD_EXT:扩展名不在白名单
"""
import base64
import binascii
import uuid
from datetime import datetime
from pathlib import Path
from typing import Tuple


BACKEND_DIR = Path(__file__).resolve().parent.parent
STORAGE_ROOT = BACKEND_DIR / "static" / "prompt-gen"
ALLOWED_EXT = {"jpg", "jpeg", "png", "webp"}
MAX_BYTES = 5 * 1024 * 1024


class StorageError(Exception):
    def __init__(self, error_type: str, message: str):
        self.error_type = error_type
        self.message = message
        super().__init__(message)


def _ext_of(filename: str) -> str:
    parts = filename.rsplit(".", 1)
    if len(parts) != 2:
        raise StorageError("BAD_EXT", "filename 必须包含扩展名")
    ext = parts[1].lower()
    if ext not in ALLOWED_EXT:
        raise StorageError(
            "BAD_EXT",
            f"扩展名 {ext!r} 不在白名单 {sorted(ALLOWED_EXT)}",
        )
    return "jpg" if ext == "jpeg" else ext


def save_image(b64: str, filename: str) -> Tuple[str, int, bytes]:
    """落盘并返回 (相对 backend/ 的 path, size_bytes, raw_bytes)。

    返回 raw_bytes 是为了让上层(service)再次喂给上游 API 时不用重新读盘。
    """
    
    if "," in b64 and b64.lstrip().startswith("data:"):
        b64 = b64.split(",", 1)[1]
    b64 = b64.strip()

    
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise StorageError("BAD_BASE64", f"base64 解码失败: {e}")

    
    if len(raw) > MAX_BYTES:
        raise StorageError(
            "TOO_LARGE",
            f"图片 {len(raw) // 1024} KB 超过上限 {MAX_BYTES // 1024} KB",
        )
    if len(raw) == 0:
        raise StorageError("BAD_BASE64", "解码后是空图")

    
    ext = _ext_of(filename)
    now = datetime.now()
    sub = STORAGE_ROOT / f"{now.year:04d}" / f"{now.month:02d}"
    sub.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    target = sub / name
    target.write_bytes(raw)

    rel = target.relative_to(BACKEND_DIR).as_posix()
    return rel, len(raw), raw


def save_raw_image(raw: bytes, ext: str = "png") -> Tuple[str, int]:
    """落盘已是 raw bytes 的图(不走 base64),返回 (相对 backend/ 的 path, size_bytes)。

    用于把 draw 上游出的产出图(/dl-file 拉回来的 PNG 字节)存到本地,跟 save_image
    共用 yyyy/mm/{uuid}.{ext} 路径与 5MB 上限,只是省掉 base64 解码这步。
    """
    ext = (ext or "png").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    if ext not in ALLOWED_EXT:
        raise StorageError("BAD_EXT", f"扩展名 {ext!r} 不在白名单 {sorted(ALLOWED_EXT)}")
    if len(raw) == 0:
        raise StorageError("BAD_BASE64", "空图")
    if len(raw) > MAX_BYTES:
        raise StorageError(
            "TOO_LARGE",
            f"图片 {len(raw) // 1024} KB 超过上限 {MAX_BYTES // 1024} KB",
        )
    now = datetime.now()
    sub = STORAGE_ROOT / f"{now.year:04d}" / f"{now.month:02d}"
    sub.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    target = sub / name
    target.write_bytes(raw)
    rel = target.relative_to(BACKEND_DIR).as_posix()
    return rel, len(raw)


def absolute_path(rel: str) -> Path:
    """把 DB 里的相对路径还原成绝对路径。"""
    return BACKEND_DIR / rel


def content_type_of(rel_path: str) -> str:
    ext = rel_path.rsplit(".", 1)[-1].lower()
    return {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
    }.get(ext, "application/octet-stream")
