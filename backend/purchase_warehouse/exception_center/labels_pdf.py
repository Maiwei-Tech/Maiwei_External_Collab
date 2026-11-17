"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
import itertools
from datetime import datetime
from typing import Any, List, Optional, Tuple

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.lib.colors import Color, black
from reportlab.pdfgen import canvas

from config import config


from purchase_warehouse.qc.pdf import (  # noqa: PLC2701
    MM,
    _clip_text,
    _ensure_fonts,
    _fit,
    _font_for,
    _line,
    _text,
    _text_w,
    _wrap_items,
)

LABEL_W = LABEL_H = 100.0

HEAD_H = 20.0        
DETAIL_H = 10.0      
BODY_H = 40.0        
META_H = 8.0         
CODE_H = 22.0        
























Y_HEAD = LABEL_H - HEAD_H              
Y_DETAIL = Y_HEAD - DETAIL_H           
Y_BODY = Y_DETAIL - BODY_H             
Y_META = Y_BODY - META_H               

PAD_X = 5.0
GREY = Color(0.40, 0.40, 0.40)




















_ASCENT_RATIO = 0.80    
_DESCENT_RATIO = 0.27   








HEAD_RULE_THICK_H = 1.2               
HEAD_RULE_THIN_H = 0.5                
HEAD_RULE_THICK_TOP = LABEL_H - 9.5   
HEAD_TEXT_BASELINE_CLEARANCE = 2.2    
HEAD_TEXT_BASELINE = Y_HEAD + HEAD_TEXT_BASELINE_CLEARANCE   
























QR_BOTTOM = 1.0
QR_CLEARANCE = 1.0
QR_SIDE = Y_META - QR_BOTTOM - QR_CLEARANCE
QR_LEVEL = "M"          
QR_QUIET_MODULES = 4    




QR_TAG_SIZE = 7.0
QR_TAG_X = PAD_X + QR_SIDE + 4.0
QR_TAG_BASELINE = (QR_BOTTOM + QR_SIDE / 2.0
                   - QR_TAG_SIZE * (_ASCENT_RATIO - _DESCENT_RATIO) / 2.0)


def _exception_deep_link(exception_id: Any) -> str:
    """二维码要编的内容:异常速览页的深链。

    `portal_base_url` 没配时回空串 —— 调用方据此**优雅降级**(不画码,人眼可读
    的号照印),不抛异常。`config.yaml` 对这个键的原话是「留空仍会优雅降级,
    所以改错了不会炸」,标签这边守住同一条承诺。

    取法与同模块 `return_cards.py` / `service.py` 的通知深链一致(同一个键、
    同样 `rstrip("/")`),别在这里另发明一套。
    """
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if not base:
        return ""
    return "%s/#/exception-info/index?exception=%s" % (base, exception_id)


def _draw_qr(c: canvas.Canvas, data: str, x: float, y: float, side: float,
             level: str = QR_LEVEL,
             quiet: int = QR_QUIET_MODULES) -> Tuple[int, float]:
    """See the collaboration README for environment and data scope."""
    widget = QrCodeWidget(data, barLevel=level, barBorder=quiet)
    widget.qr.make()
    n = widget.qr.getModuleCount()
    unit = side / (n + quiet * 2.0)

    c.saveState()
    c.setFillColor(black)
    for r, row in enumerate(widget.qr.modules):
        col = 0
        for dark, run in itertools.groupby(row, key=bool):
            span = len(list(run))
            if dark:
                c.rect((x + (col + quiet) * unit) * MM,
                       (y + side - (r + quiet + 1) * unit) * MM,
                       span * unit * MM, unit * MM, stroke=0, fill=1)
            col += span
    c.restoreState()
    return n, unit


def kind_headline(kinds: List[str]) -> str:
    """毛病带大字印什么。

    多种毛病时印「多项异常」而不是挑一个 —— 挑哪个都会让现场漏掉另一个。
    空列表兜底成「异常」,不留空白大字(数据脏不该让标签开天窗)。
    """
    if not kinds:
        return "异常"
    return kinds[0] if len(kinds) == 1 else "多项异常"


def kind_line(kinds: List[str], truncated: bool) -> str:
    """细节行前缀:把毛病逐个列出来。

    🔴 `truncated` 为真时必须缀「…等」——「少货 + 质量不良」和
    「少货 + 质量不良 …等」是两个意思,后者告诉现场「还有没列出来的」。

    这是**语义**上的完整文本(不管排不排得下),给 `_draw_one` 里的去重判断
    用(跟 `kind_headline` 比是否相同)。实际要画出来的那一行受版面宽度
    限制,可能还要再截断一次——见 `_kind_line_wrapped`,两者故意分开:
    宽度相关的截断逻辑不该污染这个纯语义函数。
    """
    s = " + ".join(kinds) if kinds else "异常"
    return (s + " …等") if truncated else s


def _kind_line_wrapped(kinds: List[str], truncated: bool, font: str,
                       size_mm: float, max_w: float) -> str:
    """See the collaboration README for environment and data scope."""
    probe = _wrap_items(kinds, " + ", font, size_mm, max_w, 1)[0]
    if not truncated or probe.endswith("…"):
        return probe
    suffix = " …等"
    suffix_w = _text_w(suffix, font, size_mm)
    line2 = _wrap_items(kinds, " + ", font, size_mm, max(max_w - suffix_w, 0.0), 1)[0]
    if line2.endswith("…"):
        return line2
    return line2 + suffix


def _draw_one(c: canvas.Canvas, exc: Any, kinds: List[str], truncated: bool,
              reporter_name: Optional[str], printed_at: datetime) -> None:
    """画一张。PDF 坐标原点在左下角,所以从上往下 = y 从大到小。"""
    inner_w = LABEL_W - PAD_X * 2

    
    
    
    _text(c, PAD_X, LABEL_H - 6.5, "异 常", _font_for("异 常"), 3.0, color=GREY)

    c.saveState()
    c.setFillColor(black)
    c.rect(PAD_X * MM, HEAD_RULE_THICK_TOP * MM, inner_w * MM,
           HEAD_RULE_THICK_H * MM, stroke=0, fill=1)
    c.rect(PAD_X * MM, Y_HEAD * MM, inner_w * MM, HEAD_RULE_THIN_H * MM,
           stroke=0, fill=1)
    c.restoreState()

    head = kind_headline(kinds)
    hsize, hlines = _fit(head, _font_for(head), inner_w, 11.0,
                         max_mm=9.0, min_mm=5.0, max_lines=1)
    
    
    
    
    hline = _clip_text(hlines[0], _font_for(head), hsize, inner_w)
    _text(c, PAD_X, HEAD_TEXT_BASELINE, hline, _font_for(head), hsize)

    
    
    
    
    
    
    
    
    
    
    
    
    
    KL_TEXT_SIZE = 3.4
    DETAIL_TEXT_MAX_MM = 3.2         
    DETAIL_LINE_GAP = 1.0            

    cur = Y_HEAD - DETAIL_LINE_GAP - KL_TEXT_SIZE * _ASCENT_RATIO   
    kl = kind_line(kinds, truncated)
    
    
    
    
    
    
    
    
    
    if kl != kind_headline(kinds):
        kl_font = _font_for(kl)
        
        
        
        
        
        
        
        
        
        
        kl_line = _kind_line_wrapped(kinds if kinds else ["异常"], truncated,
                                     kl_font, KL_TEXT_SIZE, inner_w)
        _text(c, PAD_X, cur, kl_line, kl_font, KL_TEXT_SIZE, color=GREY)

    
    
    
    detail_cur = Y_DETAIL + DETAIL_LINE_GAP + DETAIL_TEXT_MAX_MM * _DESCENT_RATIO
    detail = (getattr(exc, "exception_detail", None) or "").split("\n")[0].strip()
    if detail:
        dsize, dlines = _fit(detail, _font_for(detail), inner_w, 5.0,
                             max_mm=DETAIL_TEXT_MAX_MM, min_mm=2.5, max_lines=1)
        
        
        
        
        
        dline = _clip_text(dlines[0], _font_for(detail), dsize, inner_w)
        _text(c, PAD_X, detail_cur, dline, _font_for(detail), dsize)

    _line(c, PAD_X, Y_DETAIL, LABEL_W - PAD_X, Y_DETAIL)

    
    
    
    
    
    
    
    
    qty_raw = getattr(exc, "quantity_exception", None)
    qty = str(qty_raw) if qty_raw is not None else ""   
    qty_size = 14.0
    qty_w = _text_w(qty, _font_for(qty), qty_size) + 6.0     
    left_w = inner_w - qty_w   

    LABEL_SIZE = 2.6   

    cur = Y_DETAIL - 0.8 - LABEL_SIZE * _ASCENT_RATIO    
    _text(c, PAD_X, cur, "SKU", _font_for("SKU"), LABEL_SIZE, color=GREY)

    sku = getattr(exc, "sku", None) or "-"
    ssize, slines = _fit(sku, _font_for(sku), left_w, 16.5,
                         max_mm=15.0, min_mm=4.0, max_lines=1)
    cur -= LABEL_SIZE * _DESCENT_RATIO + 1.0 + ssize * _ASCENT_RATIO
    
    
    
    
    
    
    
    sline = _clip_text(slines[0], _font_for(sku), ssize, left_w)
    _text(c, PAD_X, cur, sline, _font_for(sku), ssize)

    cur -= ssize * _DESCENT_RATIO + 1.0
    _line(c, PAD_X, cur, LABEL_W - PAD_X, cur)

    cur -= 1.0 + LABEL_SIZE * _ASCENT_RATIO
    _text(c, PAD_X, cur, "采购单", _font_for("采购单"), LABEL_SIZE, color=GREY)

    order_sn = getattr(exc, "order_sn", None) or "-"
    psize, plines = _fit(order_sn, _font_for(order_sn), inner_w, 9.5,
                         max_mm=8.5, min_mm=3.0, max_lines=1)
    cur -= LABEL_SIZE * _DESCENT_RATIO + 1.0 + psize * _ASCENT_RATIO
    
    
    
    pline = _clip_text(plines[0], _font_for(order_sn), psize, inner_w)
    _text(c, PAD_X, cur, pline, _font_for(order_sn), psize)

    
    
    
    if cur - psize * _DESCENT_RATIO < Y_BODY:
        raise ValueError(
            "主体排不下(采购单号字面下缘 %.2f 跌破了 Y_BODY=%.1f)——"
            "SKU/采购单号内容太长,或者哪次改动把带高调小了"
            % (cur - psize * _DESCENT_RATIO, Y_BODY))

    JIAN_SIZE = 3.4   
    qty_baseline = Y_DETAIL - 2.0 - qty_size
    _text(c, LABEL_W - PAD_X - _text_w(qty, _font_for(qty), qty_size), qty_baseline,
          qty, _font_for(qty), qty_size)
    
    
    
    
    jian_baseline = qty_baseline - (qty_size * _DESCENT_RATIO + 1.0
                                    + JIAN_SIZE * _ASCENT_RATIO)
    _text(c, LABEL_W - PAD_X - _text_w("件", _font_for("件"), JIAN_SIZE), jian_baseline,
          "件", _font_for("件"), JIAN_SIZE, color=GREY)

    _line(c, PAD_X, Y_BODY, LABEL_W - PAD_X, Y_BODY)

    
    
    cur = Y_BODY - 3.0
    meta = " ".join([x for x in [
        reporter_name or "",
        (exc.reported_at.strftime("%m-%d") if getattr(exc, "reported_at", None) else ""),
    ] if x])
    _text(c, PAD_X, cur, _clip_text(meta, _font_for(meta), 3.0, inner_w),
          _font_for(meta), 3.0, color=GREY)
    cur -= 3.8

    
    stamp = "打印 " + printed_at.strftime("%m-%d %H:%M")
    _text(c, PAD_X, cur, stamp, _font_for(stamp), 2.6, color=GREY)

    
    
    
    link = _exception_deep_link(exc.id)
    if link:
        _draw_qr(c, link, PAD_X, QR_BOTTOM, QR_SIDE)

    tag = "异常 %s" % exc.id
    tag_font = _font_for(tag)
    tag = _clip_text(tag, tag_font, QR_TAG_SIZE, LABEL_W - PAD_X - QR_TAG_X)
    _text(c, QR_TAG_X, QR_TAG_BASELINE, tag, tag_font, QR_TAG_SIZE)


def build_pdf(exc: Any, *, kinds: List[str], truncated: bool,
              reporter_name: Optional[str] = None, copies: int = 1) -> bytes:
    """一份 PDF,`copies` 页,每页一张一模一样的标签。

    次品可能分几箱 / 几堆放,每处都要贴一张 —— 所以要能一次打多张。
    打印时间对同一份里的所有页取**同一个** now,免得跨秒时同一批纸上时间不一样。
    """
    _ensure_fonts()
    n = max(1, min(int(copies or 1), 20))     
    printed_at = datetime.now()

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(LABEL_W * MM, LABEL_H * MM))
    for _ in range(n):
        _draw_one(c, exc, kinds, truncated, reporter_name, printed_at)
        c.showPage()
    c.save()
    return buf.getvalue()
