"""同步使用原图，独立于发票的压缩图缓存。"""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import uuid

from PIL import Image

from .merge import SyncError


MAX_IMAGE_BYTES = 32 * 1024 * 1024
EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "BMP": "bmp", "WEBP": "webp"}


class Blobs:
    def __init__(self, root: Path):
        self.root = Path(root)

    def path(self, digest: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise SyncError("图片指纹无效")
        return self.root / digest[:2] / digest

    def put(self, data: bytes) -> str:
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise SyncError("原图为空或超过32MiB")
        try:
            with Image.open(BytesIO(data)) as picture:
                if picture.format not in EXTENSIONS:
                    raise SyncError("原图格式暂不支持无损同步")
                picture.verify()
        except Exception:
            raise SyncError("原图不是可用图片") from None
        digest = hashlib.sha256(data).hexdigest()
        path = self.path(digest)
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(digest + "." + uuid.uuid4().hex + ".tmp")
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return digest

    def get(self, digest: str) -> bytes:
        data = self.path(digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SyncError("原图缓存指纹不一致")
        return data

    def extension(self, digest: str) -> str:
        with Image.open(BytesIO(self.get(digest))) as picture:
            return EXTENSIONS[picture.format]
