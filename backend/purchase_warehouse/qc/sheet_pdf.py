"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm as MM
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    LongTable,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.lib.styles import ParagraphStyle
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.pdfgen.canvas import Canvas

from .barcode import QUIET_MODULES, code128_modules
from .pdf import _font_for

CN_FONT = "STSong-Light"
MIN_MODULE_MM = 0.25            

PAGE = landscape(A4)            
MARGIN_X = 8 * MM
MARGIN_TOP = 8 * MM
MARGIN_BOTTOM = 12 * MM         
USABLE_W = PAGE[0] - MARGIN_X * 2


COL_PCT = (5, 15, 14, 18, 12, 6, 8, 22)
COL_W = [USABLE_W * p / 100.0 for p in COL_PCT]













HEADS = ("序号", "主 SKU", "条码", "品名", "打包规格", "采购参考", "实完成", "备注（手写）")

BLANK_ROW_H = 7 * MM            
BARCODE_H = 8 * MM





_FONT_READY = False


def _ensure_font() -> None:
    """注册中文 CID 字体。只嵌引用不嵌字形,PDF 体积不受影响(同 qc/pdf.py)。"""
    global _FONT_READY
    if not _FONT_READY:
        pdfmetrics.registerFont(UnicodeCIDFont(CN_FONT))
        _FONT_READY = True





_P_HEAD = ParagraphStyle("head", fontName=CN_FONT, leading=19)
_P_META = ParagraphStyle("meta", fontName=CN_FONT, fontSize=8, leading=11,
                         textColor=colors.HexColor("#555555"))
_P_QR = ParagraphStyle("qr", fontName=CN_FONT, fontSize=7, leading=9,
                       alignment=1, textColor=colors.HexColor("#555555"))
_P_TH = ParagraphStyle("th", fontName=CN_FONT, fontSize=9, leading=12)
_P_CELL = ParagraphStyle("cell", fontName=CN_FONT, fontSize=9, leading=12)
_P_NUM = ParagraphStyle("num", fontName=CN_FONT, fontSize=9, leading=12,
                        alignment=1)
_P_SUB = ParagraphStyle("sub", fontName=CN_FONT, fontSize=8, leading=11)
_P_FOOT = ParagraphStyle("foot", fontName=CN_FONT, fontSize=9, leading=12,
                         textColor=colors.HexColor("#555555"))


def _esc(v: Any) -> str:
    """See the collaboration README for environment and data scope."""
    return (str("" if v is None else v)
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _short(iso: Optional[str]) -> str:
    """See the collaboration README for environment and data scope."""
    if not iso:
        return ""
    s = str(iso).replace("T", " ")
    return s[5:16] if len(s) >= 16 else s



class BarcodeCell(Flowable):
    """一格条码:上面 Code128 条,下面 HRI 数字。

    🔴 **不走 SVG → 拉伸**那条路。面单/小标签那边 CSS 把宽高都写死,靠
       `preserveAspectRatio="none"` 撑满;那样模块宽会被改掉,而模块宽正是
       扫得出扫不出的命门。这里按目标宽度**均分模块**,条宽是准的。
    ⚠️ 编不出码 / 压得太窄时**不抛异常**,画一句说明就完事 —— 条码是给报异常的人
       用的附加项,为它让整张组装单打不出来是把主次搞反了(同 renderSheet 的口径)。
    """

    def __init__(self, unit_id: Any, width: float):
        super().__init__()
        self.unit_id = str(unit_id)
        self.width = width
        self.height = BARCODE_H + 3.2 * MM
        try:
            self.mods: List[int] = code128_modules(self.unit_id)
        except ValueError:
            self.mods = []
        if self.mods:
            total = sum(self.mods) + QUIET_MODULES * 2
            if self.width / total < MIN_MODULE_MM:
                self.mods = []          

    def draw(self) -> None:
        c = self.canv
        if not self.mods:
            c.setFont(CN_FONT, 6)
            c.setFillColor(colors.HexColor("#b91c1c"))
            c.drawString(0, 2 * MM, "条码印不下")
            return
        total = sum(self.mods) + QUIET_MODULES * 2
        unit = self.width / total
        c.setFillColor(colors.black)
        pos = QUIET_MODULES * unit
        is_bar = True                   
        for m in self.mods:
            if is_bar:
                c.rect(pos, 3.2 * MM, m * unit, BARCODE_H, stroke=0, fill=1)
            pos += m * unit
            is_bar = not is_bar
        c.setFont("Helvetica", 7)
        c.drawString(QUIET_MODULES * unit, 0.4 * MM, self.unit_id)



class NumberedCanvas(Canvas):
    """把「2 / 4」写到右下角。

    🔴 总页数只有**全部画完之后**才知道,所以走 reportlab 的老套路:第一遍把每页
       的状态存下来,`save()` 时再逐页补页码。没有页码的后果不是难看 ——
       是掉了一页没人发现,而这张纸恰恰是一板一份、多页很常见。
    """

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._saved_states: List[Dict[str, Any]] = []

    def showPage(self):                                   # noqa: N802
        self._saved_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_states)
        for state in self._saved_states:
            self.__dict__.update(state)
            self._stamp(total)
            super().showPage()
        super().save()

    def _stamp(self, total: int) -> None:
        self.setFont(CN_FONT, 8)
        self.setFillColor(colors.HexColor("#666666"))
        self.drawRightString(PAGE[0] - MARGIN_X, MARGIN_BOTTOM - 7 * MM,
                             f"{self._pageNumber} / {total}")



def _header_cell(board: Dict[str, Any], qr_url: str, qr_note: str,
                 printed_at: str) -> Table:
    """See the collaboration README for environment and data scope."""
    left = [
        Paragraph(f'<font size="16">{_esc(board.get("board_no") or "")}</font>'
                  f'｜<font size="11">周转板组装单</font>', _P_HEAD),
        Paragraph(
            f'封板 {_esc(board.get("closed_by_name") or "—")} · '
            f'{_esc(_short(board.get("closed_at")) or "—")} · 打印 {_esc(printed_at)}',
            _P_META),
    ]
    if qr_url:
        d = qr.QrCodeWidget(qr_url)
        b = d.getBounds()
        side = 30 * MM
        dw = Drawing(side, side,
                     transform=[side / (b[2] - b[0]), 0, 0, side / (b[3] - b[1]),
                                0, 0])
        dw.add(d)
        right: Any = [dw, Paragraph("扫码开始 / 完成组装", _P_QR)]
    else:
        right = [Paragraph(f'<font color="#b91c1c">二维码未生成<br/>'
                           f'{_esc(qr_note or "无 token")}</font>', _P_QR)]

    t = Table([[left, right]], colWidths=[USABLE_W - 34 * MM, 34 * MM])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (0, 0), "TOP"),
        ("VALIGN", (1, 0), (1, 0), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t



class UnitRows:
    """一个产品在纸上占的那一组行。

    显式带着 `span` / `blank` 两组下标(相对本组),**不让调用方去猜哪行是什么** ——
    早先那版靠 `isinstance(row[0], str)` 反推,加一种行型就会静默错位。
    """

    __slots__ = ("rows", "span", "blank")

    def __init__(self, rows, span, blank):
        self.rows = rows
        self.span = span        
        self.blank = blank      

    def __len__(self):
        return len(self.rows)


def _pack_blocks(u: Dict[str, Any]) -> List[tuple]:
    """See the collaboration README for environment and data scope."""
    out: List[tuple] = []
    mats = [r for r in (u.get("package_materials") or [])
            if isinstance(r, dict) and r.get("name")]
    if mats:
        
        out.append(("包材", " / ".join(
            str(r["name"]).strip()
            + ("" if r.get("qty") in (None, "") else " ×%s" % r["qty"])
            for r in mats)))
    for label, key in (("特殊包装", "special_packings"), ("特殊情况", "special_cases")):
        names = [str(n).strip() for n in (u.get(key) or []) if str(n or "").strip()]
        if names:
            out.append((label, " / ".join(names)))
    return out


def _unit_rows(idx: int, u: Dict[str, Any]) -> UnitRows:
    """一个产品的所有行:主行 + 子件行 + 组装说明行 + 手写空行。

    这一组**必须整组落在同一页**,见 build_pdf 里的 NOSPLIT。
    """
    combo = u.get("kind") == "combo"
    kids = [c for c in (u.get("children") or []) if c and c.get("sku")]
    kind_label = "组合品" if combo else "单品"
    sku_text = str(u.get("target_sku") or "")
    sku = "<br/>".join([
        f'<font name="{_font_for(sku_text)}" size="12">{_esc(sku_text)}</font> <nobr>{kind_label}</nobr>',
        *(_esc(line) for line in u.get("sheet_po_lines", [])),
    ])
    
    
    sets = u.get("sets_expected")
    rows: List[List[Any]] = [[
        Paragraph(str(idx), _P_NUM),
        Paragraph(sku, _P_CELL),
        BarcodeCell(u.get("id"), COL_W[2] - 4 * MM),
        Paragraph(_esc(u.get("target_product_name") or ""), _P_CELL),
        Paragraph(_esc(u.get("package_spec") or ""), _P_CELL),
        Paragraph("未记录" if sets is None else str(sets), _P_NUM),
        "", "",
    ]]
    span: List[int] = []
    
    
    
    if combo and kids:
        from_ptp = u.get("plan_source") == "ptp"
        head = ("子件" if from_ptp
                else "⚠ 缺加工计划(PTP),请联系采购补建。"
                     "下列为产品档案配方,仅供核对")
        body = " · ".join(
            f'<b>{_esc(c.get("sku"))}</b>'
            + (f' ×{_esc(c.get("rate"))}' if (c.get("rate") or 1) > 1 else "")
            + (f' <i>{_esc(c.get("product_name"))}</i>' if c.get("product_name") else "")
            for c in kids)
        span.append(len(rows))
        rows.append([Paragraph(
            f'<font color="{"#666666" if from_ptp else "#b91c1c"}">{head}</font> {body}',
            _P_SUB)] + [""] * 7)
    elif combo:
        span.append(len(rows))
        rows.append([Paragraph(
            '<font color="#b91c1c">⚠ 组合品子件清单获取失败,请联系质检确认</font>',
            _P_SUB)] + [""] * 7)

    
    
    
    for label, text in _pack_blocks(u):
        span.append(len(rows))
        rows.append([Paragraph(
            f'<font color="#666666">{label}</font> {_esc(text)}',
            _P_SUB)] + [""] * 7)

    
    
    if u.get("assembly_note"):
        span.append(len(rows))
        rows.append([Paragraph(
            f'<font color="#666666">组装说明</font> {_esc(u["assembly_note"])}',
            _P_SUB)] + [""] * 7)

    
    
    
    blank_n = (len(kids) if kids else 0) if combo else 1
    blank = list(range(len(rows), len(rows) + blank_n))
    rows.extend([["", "", "", "", "", "", "", ""] for _ in range(blank_n)])
    return UnitRows(rows, span, blank)


def build_pdf(board: Dict[str, Any], units: List[Dict[str, Any]], *,
              qr_url: str = "", qr_note: str = "", printed_at: str = "") -> bytes:
    """出一张组装单 PDF(A4 横向)。"""
    _ensure_font()
    buf = io.BytesIO()

    data: List[List[Any]] = [
        [_header_cell(board, qr_url, qr_note, printed_at)] + [""] * 7,
        [Paragraph(h, _P_TH) for h in HEADS],
    ]
    style: List[tuple] = [
        ("FONTNAME", (0, 0), (-1, -1), CN_FONT),
        ("GRID", (0, 1), (-1, -1), 0.5, colors.HexColor("#999999")),
        ("SPAN", (0, 0), (-1, 0)),
        ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#f4f4f5")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 1), (-1, -1), 1.6 * MM),
        ("RIGHTPADDING", (0, 1), (-1, -1), 1.6 * MM),
        ("TOPPADDING", (0, 1), (-1, -1), 0.8 * MM),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 0.8 * MM),
        
        ("LEFTPADDING", (0, 0), (-1, 0), 0),
        ("RIGHTPADDING", (0, 0), (-1, 0), 0),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 2 * MM),
    ]

    row_heights: List[Optional[float]] = [None, None]
    r = 2
    if units:
        for i, u in enumerate(units, start=1):
            grp = _unit_rows(i, u)
            data.extend(grp.rows)
            n = len(grp)
            
            
            
            style.append(("NOSPLIT", (0, r), (-1, r + n - 1)))
            for k in grp.span:                      
                style.append(("SPAN", (0, r + k), (-1, r + k)))
            row_heights.extend([None] * n)
            for k in grp.blank:                     
                row_heights[r + k] = BLANK_ROW_H
            r += n
    else:
        data.append([Paragraph("（板上无货）", _P_CELL)] + [""] * 7)
        style.append(("SPAN", (0, r), (-1, r)))
        row_heights.append(None)

    table = LongTable(data, colWidths=COL_W, rowHeights=row_heights,
                      repeatRows=2)     
    table.setStyle(TableStyle(style))

    doc = BaseDocTemplate(
        buf, pagesize=PAGE,
        leftMargin=MARGIN_X, rightMargin=MARGIN_X,
        topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
        title=f'组装单 {board.get("board_no") or ""}',
    )
    doc.addPageTemplates([PageTemplate(
        id="sheet",
        frames=[Frame(MARGIN_X, MARGIN_BOTTOM, USABLE_W,
                      PAGE[1] - MARGIN_TOP - MARGIN_BOTTOM, id="body",
                      leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)],
    )])
    doc.build([table, Spacer(1, 5 * MM), _foot()], canvasmaker=NumberedCanvas)
    return buf.getvalue()


def _foot() -> Table:
    """页尾三条签收线 —— 只在最后一页出现一次(它不在表格里)。"""
    t = Table([[Paragraph("组装拉线", _P_FOOT), Paragraph("完成时间", _P_FOOT),
                Paragraph("组装员签名", _P_FOOT)]],
              colWidths=[USABLE_W / 3] * 3, rowHeights=[10 * MM])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), CN_FONT),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#999999")),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
    ]))
    return t
