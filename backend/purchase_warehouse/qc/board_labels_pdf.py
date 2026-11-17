"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
from typing import Any, Dict, List

from reportlab.lib.colors import black
from reportlab.pdfgen import canvas


from purchase_warehouse.inbound.labels_pdf import (  # noqa: PLC2701
    CN_FONT,
    LINE_H,
    MAX_LABELS,
    MM,
    _clamp,
    _ensure_fonts,
    _fit_lines,
    _font_for,
)
from purchase_warehouse.qc.barcode import QUIET_MODULES, code128b_modules

DEFAULT_W, DEFAULT_H = 80.0, 40.0     


PAD_RATIO = 0.06                      
CODE_RATIO = 0.42                     
GAP_RATIO = 0.05                      
NO_MAX_RATIO = 0.34                   
CAPTION_RATIO = 0.09                  

CAPTION = "质检周转板"



MIN_MODULE_MM = 0.25






NO_CODE_ASCII = "板号含非 ASCII 字符，印不了条码"
NO_CODE_LONG = "板号太长，条码印不下"


def _encode_or_reason(text: str, w: float) -> tuple[List[int], str]:
    """能印就回 `(模块序列, "")`,印不了就回 `([], 原因)`。

    **不回 bool** —— 纸上要写出到底为什么没有码,不然现场只能看到一块空白。
    """
    try:
        mods = code128b_modules(str(text))
    except ValueError:
        return [], NO_CODE_ASCII
    if w / (sum(mods) + QUIET_MODULES * 2) < MIN_MODULE_MM:
        return [], NO_CODE_LONG
    return mods, ""


def _draw_barcode(c: canvas.Canvas, mods: List[int],
                  x: float, y: float, w: float, h: float) -> None:
    """把 Code128 的模块序列画成一排矩形(左下角为 x,y,单位 mm)。

    按目标宽度**均分模块**,不经过「SVG viewBox → 拉伸」那一层,所以条宽是准的。
    两侧各留 `QUIET_MODULES` 个静区 —— 少了静区扫码枪找不到码头。
    """
    total = sum(mods) + QUIET_MODULES * 2
    unit = w / total
    c.saveState()
    c.setFillColor(black)
    pos = QUIET_MODULES * unit
    is_bar = True                     
    for m in mods:
        if is_bar:
            c.rect((x + pos) * MM, y * MM, (m * unit) * MM, h * MM,
                   stroke=0, fill=1)
        pos += m * unit
        is_bar = not is_bar
    c.restoreState()


def draw_board_label(c: canvas.Canvas, board_no: str,
                     w: float, h: float) -> None:
    """一张周转板标签:上条码 / 中板号(大字)/ 下「质检周转板」。

    **板号只印一次。** 货架那张纸要印两行(系统发的纯数字 code + 人起的别名),
    板不一样 —— 板号既是码又是名字,印两遍是重复不是冗余。
    """
    _ensure_fonts()                   
    pad = min(w, h) * PAD_RATIO
    avail_w = w - pad * 2
    avail_h = h - pad * 2
    gap = avail_h * GAP_RATIO

    code_h = avail_h * CODE_RATIO
    cap_size = avail_h * CAPTION_RATIO

    
    y = h - pad - code_h
    mods, reason = _encode_or_reason(board_no, avail_w)
    if mods:
        _draw_barcode(c, mods, pad, y, avail_w, code_h)
    else:
        
        
        r_lines, r_size = _fit_lines(
            reason, CN_FONT, avail_w, code_h, cap_size, max_lines=2,
        )
        c.saveState()
        c.setFillColor(black)
        c.setFont(CN_FONT, r_size * MM)
        r_top = y + (code_h + r_size * LINE_H * len(r_lines)) / 2
        for i, ln in enumerate(r_lines):
            c.drawCentredString(w / 2 * MM,
                                (r_top - r_size - i * r_size * LINE_H) * MM, ln)
        c.restoreState()

    
    box_top = y - gap
    box_bottom = pad + cap_size * LINE_H          
    box_h = box_top - box_bottom
    no = str(board_no or "").strip()
    if box_h > 0 and no:
        font = _font_for(no)
        lines, size = _fit_lines(
            no, font, avail_w, box_h,
            min(avail_h * NO_MAX_RATIO, box_h),
        )
        if lines:
            line_h = size * LINE_H
            block_h = line_h * len(lines)
            
            
            block_top = box_bottom + (box_h + block_h) / 2
            first_base = block_top - size
            c.saveState()
            c.setFillColor(black)
            c.setFont(font, size * MM)
            for i, ln in enumerate(lines):
                c.drawCentredString(w / 2 * MM, (first_base - i * line_h) * MM, ln)
            c.restoreState()

    c.saveState()
    c.setFillColor(black)
    c.setFont(CN_FONT, cap_size * MM)
    c.drawCentredString(w / 2 * MM, pad * MM, CAPTION)
    c.restoreState()


def build_pdf(boards: List[Dict[str, Any]],
              w: Any = DEFAULT_W, h: Any = DEFAULT_H) -> bytes:
    """一份 PDF,一页一张板标签。`w`/`h` 是**实际热敏纸**的毫米数。

    页面尺寸就是纸张尺寸,阅读器按 1:1 打出来 —— 这是它比网页可靠的全部原因。
    """
    _ensure_fonts()
    w = _clamp(w, DEFAULT_W)
    h = _clamp(h, DEFAULT_H)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w * MM, h * MM))
    c.setTitle("周转板标签")

    pages = 0
    for b in boards[:MAX_LABELS]:
        no = str(b.get("board_no") or "").strip()
        if not no:
            continue                  
        draw_board_label(c, no, w, h)
        c.showPage()
        pages += 1

    if not pages:
        
        c.setFont(CN_FONT, min(w, h) * 0.09 * MM)
        c.drawCentredString(w / 2 * MM, h / 2 * MM, "没有可打印的周转板")
        c.showPage()

    c.save()
    return buf.getvalue()


__all__ = ["build_pdf", "draw_board_label", "DEFAULT_W", "DEFAULT_H"]
