"""匿名建议的图片附件处理 —— **清洗即压缩**。

重编码本身就是清洗:Pillow 把解出来的像素重新编码成 JPEG,EXIF / GPS / 机型 /
拍摄时间 / ICC / XMP 一并丢弃。这不是额外调用,是本模块「强清洗」的**全部实现**。
原始文件名同样从头到尾不入库、不进响应(见 models.SuggestionAttachment)。

🔴 **fail-closed:解不开的字节一律拒收(422),绝不原样放行。**

   仓库现有三处压缩都是 fail-open,照抄会静默保留 EXIF:
     - purchase_warehouse/router.py:203-204 —— 小于 1.5MB 直接原样返回
       (**而截图基本都小于它**,等于对最常见的输入完全不清洗)
     - purchase_warehouse/router.py:222-224 —— 解码失败原样返回
     - pure-admin-thin/src/utils/image.ts:21-23 —— 小于 200KB 原样返回
   这里口径**相反**:本模块的匿名不变量不允许「万一没压成就放原图」。

**只收位图。** 不收的东西与理由:
  - 文档 / 压缩包:`dc:creator` / `/Author` 里带提交人姓名,而仓库没有
    python-docx、没有 pypdf,清不掉。
  - GIF:重编码成 JPEG 会变静态首帧,用户会以为传上去的还是动图。
  - HEIC / HEIF:requirements.txt 没有 pillow-heif,iPhone 原图解不开。
    fail-closed 意味着**拒收**而不是原样放行 —— 后者会让 GPS 完整入库。
  - SVG:不是位图,可内嵌脚本。
"""
import io
import logging
from dataclasses import dataclass
from typing import List

import anyio.to_thread
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

MAX_COUNT = 9
MAX_RAW_BYTES = 15 * 1024 * 1024      
MAX_OUT_BYTES = 2 * 1024 * 1024       
MAX_TOTAL_BYTES = 12 * 1024 * 1024    
MAX_SIDE = 2000                       
THUMB_SIDE = 320                      
QUALITY_LADDER = (82, 70, 60)         
THUMB_QUALITY = 75



MAX_PIXELS = 50_000_000





ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

_REJECT_MSG = "只支持 jpg / png / webp 图片(暂不支持动图、HEIC 和文档)"


@dataclass
class ProcessedImage:
    """一张洗干净的图。**刻意不带原始文件名、不带 mime** —— 统一是 JPEG。"""

    content: bytes
    thumb: bytes
    width: int
    height: int

    @property
    def size(self) -> int:
        return len(self.content)


def _encode(img: Image.Image, quality: int) -> bytes:
    """编码成 JPEG。**`comment=b""` 不是可有可无的。**

    Pillow 的 JpegImagePlugin._save 里,exif / xmp / icc_profile 都只读 `encoderinfo`
    (调用方显式传的),所以重编码天然把它们丢掉;**唯独注释多一条 `im.info` 回退**:

        comment = info.get("comment", im.info.get("comment"))

    而 `Image.open` 会把 JPEG 的 COM 段(0xFFFE)读进 `img.info["comment"]`,
    `exif_transpose` / `convert` / `copy` 一路 `self.info.copy()` 带过来 ——
    于是原图 COM 段里的任何东西会被原样写进新文件。扫描仪 / 一体机 / 企业 DLP
    水印工具都会往 COM 里写作者或设备名,那就是**没被剥掉的身份**。

    🔴 `getexif()` 结构上看不见 COM,所以「断言 EXIF 为空」的守卫抓不到这条 ——
       测试里另外用字节级 canary 钉着,别把这个参数删了。
    """
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True,
             progressive=True, comment=b"")
    return buf.getvalue()


def _to_rgb(img: Image.Image) -> Image.Image:
    """透明图贴白底 —— 否则转 JPEG 时透明区会变黑。"""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        return bg
    return img.convert("RGB")


def _process_one(raw: bytes) -> ProcessedImage:
    """一张图的完整管线。任何一步不确定都抛 422,不留 fail-open 分支。"""
    try:
        probe = Image.open(io.BytesIO(raw))
        probe.verify()  
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, _REJECT_MSG)

    try:
        img = Image.open(io.BytesIO(raw))
    except Exception:  # noqa: BLE001 —— verify 过了这里还开不了,只可能是坏文件
        raise HTTPException(422, _REJECT_MSG)

    if img.format not in ALLOWED_FORMATS:
        raise HTTPException(422, _REJECT_MSG)

    
    
    
    if getattr(img, "n_frames", 1) > 1:
        raise HTTPException(422, _REJECT_MSG)

    w, h = img.size
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS:
        raise HTTPException(422, "图片尺寸过大")

    try:
        
        img = ImageOps.exif_transpose(img)
        img = _to_rgb(img)
        if max(img.size) > MAX_SIDE:
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

        content = b""
        for quality in QUALITY_LADDER:
            content = _encode(img, quality)
            if len(content) <= MAX_OUT_BYTES:
                break
        else:
            raise HTTPException(422, "图片压缩后仍然过大,请换一张")

        thumb_img = img.copy()
        thumb_img.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
        thumb = _encode(thumb_img, THUMB_QUALITY)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 —— 解码期任何意外都算「洗不干净」,拒收
        raise HTTPException(422, _REJECT_MSG)

    return ProcessedImage(content=content, thumb=thumb, width=img.width, height=img.height)


async def read_images(files: List[UploadFile]) -> List[ProcessedImage]:
    """读 + 洗 + 压。返回顺序与上传顺序一致(决定 position)。"""
    files = [f for f in (files or []) if f is not None and f.filename]
    if not files:
        return []
    if len(files) > MAX_COUNT:
        raise HTTPException(422, f"最多上传 {MAX_COUNT} 张图片")

    result: List[ProcessedImage] = []
    total = 0
    for f in files:
        if (f.content_type or "").split(";")[0].strip().lower() not in ALLOWED_MIME:
            raise HTTPException(422, _REJECT_MSG)
        
        raw = await f.read(MAX_RAW_BYTES + 1)
        if not raw:
            raise HTTPException(422, "图片内容为空")
        if len(raw) > MAX_RAW_BYTES:
            raise HTTPException(422, "单张图片不能超过 15MB")
        
        
        
        
        
        item = await anyio.to_thread.run_sync(_process_one, raw)
        total += item.size
        if total > MAX_TOTAL_BYTES:
            raise HTTPException(422, "图片合计不能超过 12MB")
        result.append(item)
    return result
