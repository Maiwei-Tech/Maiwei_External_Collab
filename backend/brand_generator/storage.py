"""
brand_generator 报告落盘 —
PDF 原件 + pdf_region 裁出来的截图 PNG 一起存到 backend/static/brand-generator/YYYY/MM/{uuid}.{ext}。

跟 prompt_gen/storage.py 同模式:相对路径 / 月份分目录 / UUID 命名。

异常:
- BAD_FILENAME:文件名不匹配 "XXX的核名报告.pdf" 模板
- BAD_PDF:pypdfium2 读不开 / 裁剪失败
- TOO_LARGE:PDF > 20MB
"""
import io
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Tuple

from pdf_region.extract_region import extract_recommendation_region


BACKEND_DIR = Path(__file__).resolve().parent.parent
STORAGE_ROOT = BACKEND_DIR / "static" / "brand-generator"
MAX_PDF_BYTES = 20 * 1024 * 1024  



_BRAND_PATTERN = re.compile(r"^(.+?)的核名报告")


class StorageError(Exception):
    def __init__(self, error_type: str, message: str):
        self.error_type = error_type
        self.message = message
        super().__init__(message)


def parse_brand_name(filename: str) -> str:
    """从 "XXX的核名报告.pdf" 提取 "XXX"。失败抛 StorageError。"""
    if not filename:
        raise StorageError("BAD_FILENAME", "文件名为空")
    
    name = Path(filename).name
    m = _BRAND_PATTERN.match(name)
    if not m:
        raise StorageError(
            "BAD_FILENAME",
            f'文件名 {name!r} 不符合 "XXX的核名报告.pdf" 格式',
        )
    brand = m.group(1).strip()
    if not brand:
        raise StorageError("BAD_FILENAME", "解析出的商标名为空")
    return brand


def save_report(pdf_bytes: bytes, filename: str) -> Tuple[str, str, str]:
    """
    存 PDF + 裁截图。返回 (rel_pdf_path, rel_image_path, brand_name)。
    rel_* 是相对 backend/ 目录的 posix 路径,可以直接拼到 /static URL 前缀。

    上层 router 负责再做 brand_records lookup / insert / update。
    """
    if not pdf_bytes:
        raise StorageError("BAD_PDF", "PDF 内容为空")
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise StorageError(
            "TOO_LARGE",
            f"PDF {len(pdf_bytes) // 1024} KB 超过上限 {MAX_PDF_BYTES // 1024} KB",
        )

    brand_name = parse_brand_name(filename)

    
    now = datetime.now()
    sub = STORAGE_ROOT / f"{now.year:04d}" / f"{now.month:02d}"
    sub.mkdir(parents=True, exist_ok=True)
    stem = uuid.uuid4().hex
    pdf_target = sub / f"{stem}.pdf"
    img_target = sub / f"{stem}.png"

    
    pdf_target.write_bytes(pdf_bytes)

    
    try:
        img = extract_recommendation_region(pdf_target)
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        img_target.write_bytes(buf.getvalue())
    except Exception as e:
        try:
            pdf_target.unlink(missing_ok=True)
        except Exception:
            pass
        raise StorageError("BAD_PDF", f"PDF 裁剪失败: {e}")

    rel_pdf = pdf_target.relative_to(BACKEND_DIR).as_posix()
    rel_img = img_target.relative_to(BACKEND_DIR).as_posix()
    return rel_pdf, rel_img, brand_name


def absolute_path(rel: str) -> Path:
    """把 DB 里的相对路径还原成绝对路径。"""
    return BACKEND_DIR / rel
