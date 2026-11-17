"""公告公开插图保存原字节，返回网站的 HTTPS 哈希地址。"""
import io
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

import local_image_store as store

MAX_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF", ".webp": "WEBP",
}


def _store_image(raw: bytes, image_format: str) -> str:
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != image_format or image.width * image.height > store.MAX_PIXELS:
                raise ValueError()
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "图片无法读取、像素过大或格式与扩展名不一致") from None
    try:
        base = store.absolute_public_url(store.URL_PREFIX)
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or parsed.username or parsed.password
                or (parsed.port is not None and parsed.port == 0)
                or parsed.path != store.URL_PREFIX or parsed.query or parsed.fragment):
            raise ValueError()
    except ValueError:
        raise HTTPException(503, "请配置网站正式 HTTPS 地址后再上传插图") from None
    try:
        saved = store.save_public_image(raw, max_bytes=MAX_BYTES)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, "图片本地保存失败，请稍后重试") from None
    return base + saved["url"].removeprefix(store.URL_PREFIX)


async def upload_announcement_image(file: UploadFile) -> dict:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMAGE_TYPES:
        raise HTTPException(400, "仅支持 PNG、JPG、JPEG、GIF、WebP 图片")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "单张图片不能超过 10MB")
    url = await run_in_threadpool(_store_image, raw, IMAGE_TYPES[ext])
    return {"name": file.filename, "url": url, "size": len(raw)}
