"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Optional, Tuple

from reportlab.lib.colors import Color, black, white
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from .barcode import QUIET_MODULES, code128_modules

MM = 72.0 / 25.4                      



CN_FONT = "STSong-Light"
ASCII_FONT = "Helvetica-Bold"
ASCII_FONT_LIGHT = "Helvetica"
_font_ready = False


def _ensure_fonts() -> None:
    global _font_ready
    if _font_ready:
        return
    pdfmetrics.registerFont(UnicodeCIDFont(CN_FONT))
    _font_ready = True


def _font_for(text: str, bold: bool = True) -> str:
    """有非 ASCII 就用中文 CID 字体,否则用 Helvetica。

    STSong-Light 也能显示拉丁字符,但它是宋体细字重 —— SKU、PO 这些要在一米外
    认读的短码用 Helvetica-Bold 明显更清楚,所以按内容分流而不是一律用中文字体。
    """
    if any(ord(ch) > 127 for ch in str(text)):
        return CN_FONT
    return ASCII_FONT if bold else ASCII_FONT_LIGHT






LABEL_W = 100.0
LABEL_H = 100.0
LCODE_H = 18.0            
LBODY_H = 64.0            
LFOOT_H = 18.0            
LVCODE_W = 16.0           
LMAIN_PAD_X = 3.0
LMAIN_PAD_Y = 2.5
LSKU_H = 21.0             
LPO_H = 8.0
LSETS_W = 38.0            
LEXTRA_MIN_H = 17.2       






LKIDS_MIN_H = 9.4         
LNOTE_MIN_H = 5.3         



LMAT_MM = 4.0
LMAT_LEADING = 1.3
LMAT_STROKE_MM = 0.07
LMAT_LABEL_W = 7.4
LMAT_CONT_ROWS = 8
LMAT_CONT_X = 12.0
LMAT_CONT_W = 84.0
LSPK_MM = 3.3







TAG_W = 30.0
TAG_H = 15.0



TAG_LINE_H = 1.15            
TAG_MIN_MM = 2.5             
TAG_ONE_LINE_MIN_MM = 3.0    
TAG_TWO_LINE_MAX_MM = 4.78   

SKU_MAX_MM = 20.0
LSPEC_COL = (54.0, 22.2)  
LSPEC_GAP = 1.5
LSPEC_FULL_W = LSPEC_COL[0] + LSPEC_GAP + LSPEC_COL[1]   
WH_MAX_MM = 8.0           
WH_MIN_MM = 3.5           
SKU_FLOOR_MM = 6.0        
SKU_MIN_MM = 5.0
PO_MAX_MM = 3.4
PO_MIN_MM = 2.2

GREY = Color(0.33, 0.33, 0.33)
HAIRLINE = Color(0.80, 0.80, 0.80)
FILL_GREY = Color(0.94, 0.94, 0.94)




def _text_w(text: str, font: str, size_mm: float) -> float:
    """字符串在给定字号下的宽度(mm)。"""
    return pdfmetrics.stringWidth(str(text), font, size_mm * MM) / MM


def _wrap(text: str, font: str, size_mm: float, max_w: float,
          max_lines: int) -> Optional[List[str]]:
    """按宽度折行。放不进 max_lines 行就返回 None(调用方据此降字号)。

    逐字符折 —— SKU 是无空格的连续码,按词折等于不折。
    """
    lines: List[str] = []
    cur = ""
    for ch in str(text):
        trial = cur + ch
        if _text_w(trial, font, size_mm) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = ch
            if len(lines) > max_lines:
                return None
    if cur:
        lines.append(cur)
    return lines if len(lines) <= max_lines else None


def _wrap_items(items: List[str], sep: str, font: str, size_mm: float,
                max_w: float, max_lines: int) -> List[str]:
    """See the collaboration README for environment and data scope."""
    lines: List[str] = []
    cur = ""
    for i, it in enumerate(items):
        piece = it if not cur else sep + it
        if _text_w(cur + piece, font, size_mm) <= max_w or not cur:
            cur += piece
            continue
        lines.append(cur)
        if len(lines) == max_lines:
            
            last = lines[-1]
            ell = " …"
            while last and _text_w(last + ell, font, size_mm) > max_w:
                last = last[:-1]
            lines[-1] = last + ell
            return lines
        cur = it
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _fit(text: str, font: str, box_w: float, box_h: float,
         max_mm: float, min_mm: float, max_lines: int = 2,
         step: float = 0.5, line_h: float = 1.05) -> Tuple[float, List[str]]:
    """从 max_mm 往下找第一个装得进 box 的字号。

    与网页端 `fitToBox` 同一个思路,但**这里是算出来的、不是量出来的** ——
    PDF 能精确取到字符串宽度,不需要靠 DOM 的 scrollHeight 试探。
    """
    size = max_mm
    while size >= min_mm:
        lines = _wrap(text, font, size, box_w, max_lines)
        if lines and len(lines) * size * line_h <= box_h:
            return size, lines
        size -= step
    lines = _wrap(text, font, min_mm, box_w, max_lines) or [str(text)]
    return min_mm, lines




def _draw_barcode(c: canvas.Canvas, digits: str, x: float, y: float,
                  w: float, h: float, vertical: bool = False) -> None:
    """把 Code128 的模块序列画成一排矩形。

    🔴 **模块序列来自 `barcode.code128_modules`,与网页端 SVG 同一个真源。**
       条码是实扫验证过的东西,两份编码实现迟早漂,而漂了纸上看不出来。

    比 SVG 那条路更可靠的一点:这里直接按目标宽度均分模块,
    不经过「SVG viewBox → preserveAspectRatio 拉伸」这一层。

    `vertical=True` 时条码沿 y 轴延展(供面单左侧那条竖码用) ——
    货怎么摆现场控制不了,横竖各一个才保证任意朝向都有一条是水平的。
    """
    mods = code128_modules(str(digits))
    total = sum(mods) + QUIET_MODULES * 2
    span = h if vertical else w          
    unit = span / total                  
    thick = w if vertical else h         

    c.saveState()
    c.setFillColor(black)
    pos = QUIET_MODULES * unit
    is_bar = True                        
    for m in mods:
        if is_bar:
            if vertical:
                c.rect((x) * MM, (y + pos) * MM, thick * MM, (m * unit) * MM,
                       stroke=0, fill=1)
            else:
                c.rect((x + pos) * MM, y * MM, (m * unit) * MM, thick * MM,
                       stroke=0, fill=1)
        pos += m * unit
        is_bar = not is_bar
    c.restoreState()


def _line(c: canvas.Canvas, x1: float, y1: float, x2: float, y2: float,
          color: Color = HAIRLINE, width_mm: float = 0.2) -> None:
    c.saveState()
    c.setStrokeColor(color)
    c.setLineWidth(width_mm * MM)
    c.line(x1 * MM, y1 * MM, x2 * MM, y2 * MM)
    c.restoreState()


def _text(c: canvas.Canvas, x: float, y: float, s: str, font: str,
          size_mm: float, color: Color = black) -> None:
    """在 (x, y) 画一行字。y 是**基线**,PDF 坐标原点在左下角。"""
    c.saveState()
    c.setFillColor(color)
    c.setFont(font, size_mm * MM)
    c.drawString(x * MM, y * MM, str(s))
    c.restoreState()


def _clip_text(text: str, font: str, size_mm: float, max_w: float) -> str:
    """单行截断,尾部加省略号 —— 截断必须是**看得见**的。

    静默截断是这张纸最阴的失效模式:屏幕上正常,纸上少一块,没人知道。
    """
    s = str(text or "")
    if _text_w(s, font, size_mm) <= max_w:
        return s
    ell = "…"
    while s and _text_w(s + ell, font, size_mm) > max_w:
        s = s[:-1]
    return s + ell if s else ""




def _dims(u: Dict[str, Any]) -> str:
    """尺寸串。

    ⚠️ 分隔符用 ASCII 的 `x` 而不是网页端的 `×` —— 只要串里混进一个非 ASCII 字符,
    整串就得走 CID 中文字体,而那个字体给拉丁字符排的是**全角**宽度,
    `cm` 会渲染成 `c m`、数字之间也拉开老远。纸是给人一眼读数的,可读性优先。
    """
    v = [u.get("length_cm"), u.get("width_cm"), u.get("height_cm")]
    if all(x is not None for x in v):
        return "x".join(_num(x) for x in v) + " cm"
    return ""


def _num(x: Any) -> str:
    """去掉无意义的小数尾巴:30.0 → 30,48.50 → 48.5。"""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    return str(int(f)) if f == int(f) else ("%g" % f)


def _pack_materials(u: Dict[str, Any]) -> str:
    """包材那一格的文本:`名称 ×数量 / 名称 ×数量`。

    v102 起包材是**从名录里多选、每种各填用量**(`package_materials`);
    改版之前那批单元只有自由文本 `package_material`(+ `package_material_qty`),
    它们的历史值还在库里,**重打老面单时必须照样印得出来** ——
    不给回落分支的话那一格会变成空白,而且不报错。

    ⚠️ 用量为空**不补 0**:0 会被现场读成「这个包材不用」,那是另一回事
       (与 `service.normalize_pack_materials` 同一条口径)。

    ⚠️ 这里用全角 `×` 而不是 `_dims` 那种 ASCII 的 `x` —— 包材名本来就是中文
       (「OPP袋 15(开口)*36+4」),整串无论如何都要走 CID 中文字体,
       `_dims` 那条「别混进非 ASCII」的顾虑在这里不成立。

    🔴 这条拼接规则有四份实现:本函数、`sheet_pdf._pack_blocks`、
       `qc-labels.html` 的 `packMaterials`(面单预览与组装单预览共用它)。
       改一处就得改四处 —— 纸是同一张纸。
    """
    def one(name: Any, qty: Any) -> str:
        s = str(name or "").strip()
        if not s or qty in (None, ""):
            return s
        return "%s ×%s" % (s, qty)

    return " / ".join(_pack_items(u))


def _pack_items(u: Dict[str, Any]) -> List[str]:
    """包材的**条目列表**(不是拼好的串)。

    排版由 material_label_layout 统一处理，优先保留完整规格和用量。
    ⚠ `_pack_materials` 仍然存在且行为不变(有守卫直接断言它的返回值)。
    """
    def one(name: Any, qty: Any) -> str:
        s = str(name or "").strip()
        if not s or qty in (None, ""):
            return s
        return "%s ×%s" % (s, qty)

    rows = [r for r in (u.get("package_materials") or [])
            if isinstance(r, dict) and r.get("name")]
    if rows:
        return [one(r.get("name"), r.get("qty")) for r in rows]
    old = one(u.get("package_material"), u.get("package_material_qty"))
    return [old] if old else []


def _spk_items(u: Dict[str, Any]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    return [s for s in (str(x).strip() for x in (u.get("special_packings") or [])) if s]


def _sku_box_height(u: Dict[str, Any]) -> float:
    """See the collaboration README for environment and data scope."""
    avail = LBODY_H - LMAIN_PAD_Y * 2
    return max(SKU_FLOOR_MM,
               min(LSKU_H, avail - _label_fixed_h(u, with_note=_show_note(u))))


def _label_fixed_h(u: Dict[str, Any], *, with_note: bool,
                   material_lines: Optional[int] = None) -> float:
    """SKU 框之外,主体里各块的固定占用(与 CSS 的 margin/padding 逐项对应)。"""
    fixed = 0.6 + 3.4 * 1.3                       
    fixed += 1.2 + 1.2 + LPO_H if u.get("order_sns") else 0   
    fixed += 1.2 + 1.2 + (2 * 3.4 * 1.3 + 0.9)    
    lines = _mat_lines(u) if material_lines is None else material_lines
    if lines:
        fixed += 0.9 + LMAT_MM * LMAT_LEADING * lines
    if _spk_items(u):
        fixed += 0.9 + LSPK_MM * 1.3              
    if _kid_items(u):
        fixed += 1.2 + LKIDS_MIN_H
    if with_note and u.get("assembly_note"):
        fixed += 1.2 + LNOTE_MIN_H
    return fixed


def _mat_lines(u: Dict[str, Any]) -> int:
    """主签包材行数；预览和PDF使用同一份排版结果。"""
    return len(material_label_layout(u)["main_lines"])


def _wrap_material(text: str, width: float) -> List[str]:
    """尽量保留完整规格/用量；单个超宽词也必须换行，不能冲出纸边。"""
    tokens = re.findall(
        r"\d+(?:\.\d+)?(?:[（(][^()（）]*[）)])?(?:[*xX×+/-]\d+(?:\.\d+)?)*(?:cm|mm)?"
        r"|×\d+(?:\.\d+)?|[A-Za-z0-9._/-]+|\s+|.", str(text), re.DOTALL)
    lines, current = [], ""
    for token in tokens:
        pieces = [token] if _material_width(token) <= width else list(token)
        for piece in pieces:
            if current and _material_width(current + piece) > width:
                lines.append(current)
                current = ""
            current += piece
    if current:
        lines.append(current)
    return lines


def _material_width(text: str) -> float:
    """兼顾CID和预览宋体：后者的ASCII至少占半字，不能只按CID窄字宽塞行。"""
    return sum(max(_text_w(ch, CN_FONT, LMAT_MM),
                   LMAT_MM * (0.5 if ord(ch) < 128 else 1.0)) for ch in text)


def material_label_layout(u: Dict[str, Any]) -> Dict[str, Any]:
    """纯排版，无数据库写入。主签放不下时，续签从第1项起完整列出。

    由 /labels 返回给网页，build_pdf 用同一函数重算。不能在HTML里另写一套分页。
    """
    _ensure_fonts()
    items = _pack_items(u)
    pages = []
    if not items:
        main_lines = []
    else:
        main_lines = [line for item in items
                      for line in _wrap_material(item, LSPEC_FULL_W - LMAT_LABEL_W - 0.3)]
        available = (LBODY_H - 2 * LMAIN_PAD_Y - SKU_FLOOR_MM
                     - _label_fixed_h(u, with_note=False, material_lines=0) - 0.9)
        capacity = max(1, int(available // (LMAT_MM * LMAT_LEADING)))
        if len(main_lines) > capacity:
            rows = []
            for index, item in enumerate(items, 1):
                rows.extend({"item": index, "start": n == 0, "text": line}
                            for n, line in enumerate(_wrap_material(item, LMAT_CONT_W - 0.2)))
            pages = [rows[n:n + LMAT_CONT_ROWS] for n in range(0, len(rows), LMAT_CONT_ROWS)]
            for page in pages:
                for n, row in enumerate(page):
                    row["number"] = (str(row["item"]) if row["start"] else
                                     str(row["item"]) + "续" if n == 0 else "")
            main_lines = [f"{len(items)}项，见包材续签（{len(pages)}张）"]
    
    show_note = bool(u.get("assembly_note") and LBODY_H - 2 * LMAIN_PAD_Y
                     - _label_fixed_h(u, with_note=True, material_lines=len(main_lines)) >= SKU_FLOOR_MM)
    return {"item_count": len(items), "main_lines": main_lines,
            "continuation_pages": pages, "show_note": show_note}


def _material_text(c: canvas.Canvas, x: float, y: float, text: str) -> None:
    """CID宋体无粗字重：用轻描边真实加粗，HTML的font-weight不会进入PDF。"""
    c.saveState()
    c.setFillColor(black)
    c.setStrokeColor(black)
    c.setLineWidth(LMAT_STROKE_MM * MM)
    obj = c.beginText(x * MM, y * MM)
    obj.setFont(CN_FONT, LMAT_MM * MM)
    obj.setTextRenderMode(2)
    obj.textOut(str(text))
    c.drawText(obj)
    c.restoreState()


def _show_note(u: Dict[str, Any]) -> bool:
    """See the collaboration README for environment and data scope."""
    return material_label_layout(u)["show_note"]


def _kid_items(u: Dict[str, Any]) -> List[str]:
    """子件清单的**条目列表**(不是拼好的串)—— 折行要在条目边界上做。

    倍率用 ASCII 的 `x`,理由同 `_dims`:混进非 ASCII 就得走中文字体,
    子件号是要逐字核对的短码,该用 Helvetica-Bold 而不是宋体细字重。
    """
    kids = [k for k in (u.get("children") or []) if k and k.get("sku")]
    return [
        str(k["sku"]) + (" x%s" % k["rate"] if (k.get("rate") or 1) > 1 else "")
        for k in kids
    ]


def draw_label(c: canvas.Canvas, u: Dict[str, Any]) -> None:
    """一张 100×100mm 面单。坐标系原点在纸的**左下角**。"""
    _ensure_fonts()
    combo = u.get("kind") == "combo"
    unit_id = str(u.get("id") or "")

    
    code_y = LABEL_H - LCODE_H
    _draw_barcode(c, unit_id, 4.0, code_y + 2.0, LABEL_W - 8.0, LCODE_H - 4.0)

    
    body_top = code_y
    body_bottom = LFOOT_H
    _draw_barcode(c, unit_id, 3.0, body_bottom + 1.5,
                  LVCODE_W - 6.0, LBODY_H - 3.0, vertical=True)
    _line(c, LVCODE_W, body_bottom, LVCODE_W, body_top)

    
    x0 = LVCODE_W + LMAIN_PAD_X
    main_w = LABEL_W - LVCODE_W - LMAIN_PAD_X * 2
    y = body_top - LMAIN_PAD_Y                    

    
    sku_h = _sku_box_height(u)
    sku_w = main_w - (10.0 if combo else 0)   
    sku = str(u.get("target_sku") or "")
    sku_font = _font_for(sku)
    size, lines = _fit(sku, sku_font, sku_w, sku_h, SKU_MAX_MM, SKU_MIN_MM,
                       max_lines=2, line_h=1.05)
    ty = y - size                                  
    for ln in lines:
        _text(c, x0, ty, ln, sku_font, size)
        ty -= size * 1.05
    y -= sku_h

    
    
    
    if combo:
        bw, bx = 8.5, LABEL_W - LMAIN_PAD_X - 8.5
        
        
        
        
        txt = "组合"
        size = min(5.4, (sku_h - 1.2) / (len(txt) * 1.18))
        c.saveState()
        c.setFillColor(black)
        c.rect(bx * MM, y * MM, bw * MM, sku_h * MM, stroke=0, fill=1)
        
        
        
        
        
        c.setFillColor(white)
        c.setStrokeColor(white)
        c.setLineWidth(0.2 * MM)
        step = size * 1.18
        cy = y + sku_h / 2 + (len(txt) - 1) * step / 2 - size * 0.35
        for ch in txt:
            to = c.beginText()
            to.setTextRenderMode(2)
            to.setFont(CN_FONT, size * MM)
            to.setTextOrigin((bx + (bw - size) / 2) * MM, cy * MM)
            to.textOut(ch)
            c.drawText(to)
            cy -= step
        c.restoreState()

    
    y -= 0.6
    name_f = _font_for(u.get("target_product_name") or "", bold=False)
    _text(c, x0, y - 3.4, _clip_text(u.get("target_product_name") or "",
                                     name_f, 3.4, main_w), name_f, 3.4, GREY)
    y -= 3.4 * 1.3

    
    
    pos = [p for p in (u.get("order_sns") or []) if p]
    if pos:
        y -= 1.2
        _line(c, x0, y, x0 + main_w, y)
        y -= 1.2
        lbl_w = _text_w("PO ", ASCII_FONT_LIGHT, 3.0)
        avail_w = main_w - lbl_w
        
        
        po_size, po_lines = PO_MIN_MM, []
        s = PO_MAX_MM
        while s >= PO_MIN_MM:
            ls = _wrap_items(pos, " / ", ASCII_FONT_LIGHT, s, avail_w, 3)
            if len(ls) * s * 1.3 <= LPO_H and not any("…" in x for x in ls):
                po_size, po_lines = s, ls
                break
            s -= 0.2
        if not po_lines:
            
            po_size = PO_MIN_MM
            po_lines = _wrap_items(pos, " / ", ASCII_FONT_LIGHT, po_size, avail_w,
                                   max(1, int(LPO_H // (po_size * 1.3))))
        _text(c, x0, y - po_size, "PO", ASCII_FONT_LIGHT, 3.0, GREY)
        py = y - po_size
        for ln in po_lines:
            _text(c, x0 + lbl_w, py, ln, ASCII_FONT_LIGHT, po_size)
            py -= po_size * 1.3
        y -= LPO_H

    note_on = _show_note(u)

    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    y -= 1.2
    _line(c, x0, y, x0 + main_w, y)
    y -= 1.2
    col, gap, full = LSPEC_COL, LSPEC_GAP, LSPEC_FULL_W
    
    
    
    
    
    
    
    
    
    sets = u.get("sets_expected")
    if sets is None:
        sets = u.get("sets_available")
    handoff = u.get("batch_handoff")
    if handoff is not None:
        quantity = handoff.get("single_quantity")
        quantity_cell = ("本批", "按本批实物" if quantity is None else f"{quantity} 采购单位")
    else:
        quantity_cell = ("应做", "" if sets is None else "%s 套" % sets)
    cells_row1 = (("尺寸", _dims(u)),
                  quantity_cell)
    row_h = 3.4 * 1.3
    cx = x0
    for (lbl, val), w in zip(cells_row1, col):
        if val:
            _cell(c, cx, y - 3.4, lbl, val, w)
        cx += w + gap
    y -= row_h + 0.9
    _cell(c, x0, y - 3.4, "打包", u.get("package_spec"), full)
    y -= row_h

    
    material_lines = material_label_layout(u)["main_lines"]
    if material_lines:
        y -= 0.9
        lw = LMAT_LABEL_W
        _text(c, x0, y - LMAT_MM, "包材", CN_FONT, 3.2, GREY)
        for ln in material_lines:
            _material_text(c, x0 + lw, y - LMAT_MM, ln)
            y -= LMAT_MM * LMAT_LEADING

    
    
    
    
    spks = _spk_items(u)
    if spks:
        y -= 0.9
        _cell(c, x0, y - LSPK_MM, "特包", " / ".join(spks), full, LSPK_MM)
        y -= LSPK_MM * 1.3

    
    kids = _kid_items(u) if combo else []
    
    
    note = u.get("assembly_note") if note_on else None
    if kids or note:
        y -= 1.2
        _line(c, x0, y, x0 + main_w, y)
        y -= 1.2
        if kids:
            
            
            head = "子件 %d 件" % len(kids)
            hw = _text_w(head + " ", CN_FONT, 3.0)
            _text(c, x0, y - 3.6, head, CN_FONT, 3.0, GREY)
            for i, ln in enumerate(
                    _wrap_items(kids, " / ", ASCII_FONT, 3.6, main_w - hw, 2)):
                _text(c, x0 + (hw if i == 0 else 0), y - 3.6, ln, ASCII_FONT, 3.6)
                y -= 3.6 * 1.3
        if note:
            f = _font_for(note, bold=False)
            _line(c, x0, y - 4.3, x0, y - 0.6, black, 0.7)
            _text(c, x0 + 1.5, y - 3.3,
                  _clip_text(note, f, 3.3, main_w - 1.5), f, 3.3, GREY)
            y -= 3.3 * 1.3

    
    _line(c, 0, LFOOT_H, LABEL_W, LFOOT_H)
    qc = "质检 %s %s" % (u.get("qc_user_name") or "", _short(u.get("qc_at")))
    info_w = LABEL_W - LMAIN_PAD_X * 2 - LSETS_W - 2.0
    board = ("板 %s" % u["board_no"]) if u.get("board_no") else ""
    bw2 = _text_w(board, CN_FONT, 3.6) if board else 0
    
    
    
    
    
    
    
    
    
    wh = str(u.get("warehouse_name") or "").strip()
    if wh:
        wsz = WH_MAX_MM
        while wsz > WH_MIN_MM and _text_w(wh, CN_FONT, wsz) > info_w:
            wsz -= 0.5
        sh_in = LFOOT_H - 3.0
        base = 1.5 + (sh_in - (wsz * 1.25 + 3.0 * 1.25)) / 2
        _text(c, LMAIN_PAD_X, base + 3.75 + wsz * 0.25,
              _clip_text(wh, CN_FONT, wsz, info_w), CN_FONT, wsz)
        qc_y = base + 0.75
    else:
        qc_y = LFOOT_H / 2 - 1.5

    
    _text(c, LMAIN_PAD_X, qc_y,
          _clip_text(qc, CN_FONT, 3.0, info_w - bw2 - 2.0), CN_FONT, 3.0, GREY)
    if board:
        _text(c, LMAIN_PAD_X + info_w - bw2, qc_y - 0.3, board, CN_FONT, 3.6)

    
    
    sx = LABEL_W - LMAIN_PAD_X - LSETS_W
    sy = 1.5
    sh = LFOOT_H - 3.0
    c.saveState()
    c.setStrokeColor(black)
    c.setLineWidth(0.4 * MM)
    c.rect(sx * MM, sy * MM, LSETS_W * MM, sh * MM, stroke=1, fill=0)
    c.setFillColor(FILL_GREY)
    c.rect(sx * MM, (sy + sh - 4.5) * MM, LSETS_W * MM, 4.5 * MM, stroke=0, fill=1)
    c.setStrokeColor(GREY)
    c.setLineWidth(0.3 * MM)
    c.line(sx * MM, (sy + sh - 4.5) * MM, (sx + LSETS_W) * MM, (sy + sh - 4.5) * MM)
    c.restoreState()
    tw = _text_w("组装套数", CN_FONT, 3.0)
    _text(c, sx + (LSETS_W - tw) / 2, sy + sh - 3.6, "组装套数", CN_FONT, 3.0)


def _cell(c: canvas.Canvas, x: float, y: float, label: str, val: Any,
          w: float, size: float = 3.4) -> None:
    """规格网格的一格:小灰标签 + 值,超宽截断(可见)。

    ⚠ 值的可用宽是 `w - 标签宽`,**不是 w** —— 排版算预算时容易把这 7.5mm 算漏。
    """
    if val in (None, ""):
        return
    lw = _text_w(label + " ", CN_FONT, size)
    _text(c, x, y, label, CN_FONT, size, GREY)
    f = _font_for(val)
    _text(c, x + lw, y, _clip_text(val, f, size, w - lw), f, size)


def _short(ts: Any) -> str:
    """See the collaboration README for environment and data scope."""
    s = str(ts or "")
    return s[5:16].replace("T", " ") if len(s) >= 16 else ""




def tag_layout(sku: str, font: Optional[str] = None) -> Tuple[float, List[str]]:
    """See the collaboration README for environment and data scope."""
    f = font or _font_for(sku)
    bw, bh = TAG_W - 4.0, TAG_H - 4.0
    text = str(sku)

    
    one = None
    s = int(min(9.5, bh / TAG_LINE_H) / 0.25) * 0.25
    while s >= TAG_MIN_MM:
        if _text_w(text, f, s) <= bw:
            one = s
            break
        s -= 0.25

    if one is not None and one >= TAG_ONE_LINE_MIN_MM:
        return one, [text]

    size, lines = _fit(text, f, bw, bh, TAG_TWO_LINE_MAX_MM, TAG_MIN_MM,
                       max_lines=2, step=0.25, line_h=TAG_LINE_H)
    
    if one is not None and one >= size:
        return one, [text]
    return size, lines


def draw_tag(c: canvas.Canvas, sku: str) -> None:
    """See the collaboration README for environment and data scope."""
    _ensure_fonts()
    f = _font_for(sku)
    size, lines = tag_layout(sku, f)
    total_h = len(lines) * size * TAG_LINE_H
    ty = TAG_H / 2 + total_h / 2 - size
    for ln in lines:
        
        
        
        
        ln = _clip_text(ln, f, size, TAG_W - 4.0)
        w = _text_w(ln, f, size)
        _text(c, (TAG_W - w) / 2, ty, ln, f, size)
        ty -= size * 1.15




def draw_material_continuation(c: canvas.Canvas, u: Dict[str, Any],
                               rows: List[Dict[str, Any]], page: int, total: int,
                               item_count: int) -> None:
    """与主签相邻的100×100包材续签；同SKU、同条码，清单不截断。"""
    _draw_barcode(c, str(u.get("id") or ""), 4, 84, 92, 14)
    _text(c, 4, 75, f"包材续签 {page}/{total}", CN_FONT, 5)
    sku = str(u.get("target_sku") or "")
    font = _font_for(sku)
    size, lines = _fit(sku, font, 92, 15, 8, 3, max_lines=2, line_h=1.05)
    for n, line in enumerate(lines):
        _text(c, 4, 71 - size - n * size * 1.05, line, font, size)
    _text(c, 4, 52, f"包材共{item_count}项 · 与同SKU主签一起使用", CN_FONT, 3.2)
    _line(c, 4, 49, 96, 49)
    for n, row in enumerate(rows):
        y = 43 - n * LMAT_MM * LMAT_LEADING
        if row["number"]:
            _text(c, 4, y, row["number"], CN_FONT, 3)
        _material_text(c, LMAT_CONT_X, y, row["text"])
    _text(c, 4, 3, "包材续签 · 纸张100×100mm", CN_FONT, 2.8, GREY)


def build_pdf(units: List[Dict[str, Any]], view: str) -> bytes:
    """一份 PDF,一页一张标签。

    `view='label'` 每单元一张主签，必要时紧随包材续签；`view='tag'` 张数规则不变。
    """
    _ensure_fonts()
    buf = io.BytesIO()

    if view == "tag":
        page = (TAG_W * MM, TAG_H * MM)
    else:
        page = (LABEL_W * MM, LABEL_H * MM)

    c = canvas.Canvas(buf, pagesize=page)
    c.setTitle("质检面单" if view == "label" else "SKU 小标签")

    pages = 0
    for u in units:
        if view == "tag":
            
            
            
            
            
            n = u.get("_tag_count")
            handoff = u.get("batch_handoff")
            if n is None and handoff is not None:
                n = handoff.get("single_quantity")
            if n is None and handoff is None:
                n = u.get("sets_expected")
            if n is None and handoff is None:
                n = u.get("sets_available")
            if n is None:
                n = 0
            n = max(0, min(int(n), 500))
            
            
            
            
            
            
            
            
            
            if n and pages:
                c.showPage()
                pages += 1
            for _ in range(n):
                draw_tag(c, u.get("target_sku") or "")
                c.showPage()
                pages += 1
        else:
            draw_label(c, u)
            c.showPage()
            pages += 1
            layout = material_label_layout(u)
            continuations = layout["continuation_pages"]
            for n, rows in enumerate(continuations, 1):
                draw_material_continuation(c, u, rows, n, len(continuations),
                                           layout["item_count"])
                c.showPage()
                pages += 1

    if not pages:
        
        c.setFont(CN_FONT, 4 * MM)
        c.drawString(6 * MM, (page[1] / MM / 2) * MM, "没有可打印的内容")
        c.showPage()

    c.save()
    return buf.getvalue()
