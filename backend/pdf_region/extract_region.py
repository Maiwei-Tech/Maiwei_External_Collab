"""See the collaboration README for environment and data scope."""
from pathlib import Path
from typing import Union

import pypdfium2 as pdfium
from PIL import Image


RENDER_SCALE = 2.0
TARGET_PAGE_INDEX = 0
TARGET_BBOX = (50, 314, 1133, 850)


def extract_recommendation_region(pdf_path: Union[str, Path]) -> Image.Image:
    """
    渲染指定页 → 按像素 bbox 裁剪 → 返回 PIL Image。

    调用方负责把返回的 Image 保存或转字节流(image.save(buf, "PNG"))。
    本函数对 pdf_path 失败 / 页索引越界等异常不做兜底,直接抛 — 让调用方决定怎么处理。
    """
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[TARGET_PAGE_INDEX]
        try:
            full = page.render(scale=RENDER_SCALE).to_pil()
            return full.crop(TARGET_BBOX)
        finally:
            page.close()
    finally:
        pdf.close()
