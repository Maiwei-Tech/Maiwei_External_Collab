"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Tuple

from reportlab.lib.colors import black
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from purchase_warehouse.qc.barcode import QUIET_MODULES, code128_modules

MM = 72.0 / 25.4                      

CN_FONT = "STSong-Light"
ASCII_FONT = "Helvetica-Bold"
_font_ready = False


DEFAULT_W, DEFAULT_H = 80.0, 40.0
MIN_MM, MAX_MM = 20.0, 300.0
MAX_LABELS = 200                      


PAD_RATIO = 0.06                      
CODE_RATIO = 0.42                     
NUM_RATIO = 0.11                      
NAME_MAX_RATIO = 0.30                 
GAP_RATIO = 0.05                      


def _ensure_fonts() -> None:
    """注册中文 CID 字体。**查一下再注册** —— 质检那份 PDF 也会注册同一个,
    两边都跑过的进程里重复注册 reportlab 会报错。"""
    global _font_ready
    if _font_ready:
        return
    if CN_FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(CN_FONT))
    _font_ready = True


def _font_for(text: str) -> str:
    """有非 ASCII 就用中文字体,否则 Helvetica-Bold(更粗,远看更清楚)。"""
    return CN_FONT if any(ord(ch) > 127 for ch in str(text)) else ASCII_FONT


def _text_w(text: str, font: str, size_mm: float) -> float:
    return pdfmetrics.stringWidth(str(text), font, size_mm * MM) / MM


def _draw_barcode(c: canvas.Canvas, digits: str,
                  x: float, y: float, w: float, h: float) -> None:
    """把 Code128 的模块序列画成一排矩形(左下角为 x,y,单位 mm)。

    按目标宽度**均分模块**,不经过「SVG viewBox → 拉伸」那一层,所以条宽是准的。
    两侧各留 `QUIET_MODULES` 个静区 —— 少了静区扫码枪找不到码头。
    """
    mods = code128_modules(str(digits))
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


LINE_H = 1.18                         


def _wrap(s: str, font: str, size_mm: float, max_w: float,
          max_lines: int) -> List[str]:
    """按宽度硬折行(中文没有词边界,逐字断最稳)。超过 `max_lines` 就返回空 = 排不下。"""
    lines: List[str] = []
    cur = ""
    for ch in s:
        if _text_w(cur + ch, font, size_mm) <= max_w or not cur:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                return []             
    if cur:
        lines.append(cur)
    return lines


def _fit_lines(name: str, font: str, max_w: float, max_h: float,
               size_mm: float, max_lines: int = 2) -> Tuple[List[str], float]:
    """把别名排进 `max_w` × `max_h` 的框里,放不下就**缩字号**再试。

    🔴 **宽高都要判**。只判宽度的话两行字会一路长出纸外 —— 第一版就是这么翻的:
       10.5mm 的字排两行要 25mm,而留给它的框只有 13mm,结果压住条码数字、
       最后一行直接切在纸边上。

    🔴 缩字号而不是截断:货架名是人用来找架子的,截掉一半就失去意义 ——
       宁可小一点也要印全。缩到下限还排不下才截断(那是极端长名字)。
    """
    s = str(name or "").strip()
    if not s:
        return [], size_mm
    while size_mm > 1.2:
        lines = _wrap(s, font, size_mm, max_w, max_lines)
        if lines and len(lines) * size_mm * LINE_H <= max_h:
            return lines, size_mm
        size_mm *= 0.9
    return [_clip(s, font, size_mm, max_w)], size_mm


def _clip(s: str, font: str, size_mm: float, max_w: float) -> str:
    """单行截断,尾部加省略号 —— 截断必须是**看得见**的。

    静默截断是这张纸最阴的失效模式:屏幕上正常,纸上少一块,没人知道。
    """
    if _text_w(s, font, size_mm) <= max_w:
        return s
    while s and _text_w(s + "…", font, size_mm) > max_w:
        s = s[:-1]
    return s + "…" if s else ""


def draw_shelf_label(c: canvas.Canvas, code: str, name: str,
                     w: float, h: float) -> None:
    """一张货架标签:上条码 / 中条码数字 / 下别名。**别名最大**。

    三块的尺寸全部按纸张比例算,所以换任何规格的纸,版面观感一致 ——
    这正是网页版做不到、最后逼出 PDF 的地方之一。
    """
    pad = min(w, h) * PAD_RATIO
    avail_w = w - pad * 2
    avail_h = h - pad * 2
    gap = avail_h * GAP_RATIO

    code_h = avail_h * CODE_RATIO
    num_size = avail_h * NUM_RATIO

    
    y = h - pad - code_h
    _draw_barcode(c, code, pad, y, avail_w, code_h)

    
    y -= gap + num_size
    c.saveState()
    c.setFillColor(black)
    c.setFont(ASCII_FONT, num_size * MM)
    c.drawCentredString(w / 2 * MM, y * MM, str(code))
    c.restoreState()

    
    name_font = _font_for(name)
    box_top = y - gap                 
    box_h = box_top - pad
    if box_h > 0:
        lines, size = _fit_lines(
            name, name_font, avail_w, box_h,
            min(avail_h * NAME_MAX_RATIO, box_h),
        )
        if lines:
            line_h = size * LINE_H
            block_h = line_h * len(lines)
            
            
            block_top = pad + (box_h + block_h) / 2
            first_base = block_top - size
            c.saveState()
            c.setFillColor(black)
            c.setFont(name_font, size * MM)
            for i, ln in enumerate(lines):
                c.drawCentredString(w / 2 * MM, (first_base - i * line_h) * MM, ln)
            c.restoreState()


def _clamp(v: Any, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return max(MIN_MM, min(MAX_MM, f))


def build_pdf(shelves: List[Dict[str, Any]],
              w: Any = DEFAULT_W, h: Any = DEFAULT_H) -> bytes:
    """一份 PDF,一页一张货架标签。`w`/`h` 是**实际热敏纸**的毫米数。

    页面尺寸就是纸张尺寸,阅读器按 1:1 打出来 —— 这是它比网页可靠的全部原因。
    """
    _ensure_fonts()
    w = _clamp(w, DEFAULT_W)
    h = _clamp(h, DEFAULT_H)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w * MM, h * MM))
    c.setTitle("货架标签")

    pages = 0
    for s in shelves[:MAX_LABELS]:
        code = str(s.get("code") or "").strip()
        if not code.isdigit():
            
            
            continue
        draw_shelf_label(c, code, s.get("name") or "", w, h)
        c.showPage()
        pages += 1

    if not pages:
        
        c.setFont(CN_FONT, min(w, h) * 0.09 * MM)
        c.drawCentredString(w / 2 * MM, h / 2 * MM, "没有可打印的货架")
        c.showPage()

    c.save()
    return buf.getvalue()
