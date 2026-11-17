"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Dict, List

from reportlab.lib.colors import black
from reportlab.pdfgen import canvas

from config import config



from purchase_warehouse.exception_center.labels_pdf import (  # noqa: PLC2701
    GREY,
    _ASCENT_RATIO,
    _DESCENT_RATIO,
    _draw_qr,
)
from purchase_warehouse.qc.pdf import (  # noqa: PLC2701
    MM,
    _clip_text,
    _ensure_fonts,
    _fit,
    _font_for,
    _line,
    _text,
    _text_w,
    _wrap,
)

LABEL_W = LABEL_H = 100.0

HEAD_H = 20.0     
NAME_H = 10.0     
BODY_H = 40.0     
META_H = 8.0      
CODE_H = 22.0     




Y_HEAD = LABEL_H - HEAD_H
Y_NAME = Y_HEAD - NAME_H
Y_BODY = Y_NAME - BODY_H
Y_META = Y_BODY - META_H

PAD_X = 5.0
INNER_W = LABEL_W - PAD_X * 2

HEAD_RULE_THICK_H = 1.2
HEAD_RULE_THIN_H = 0.5
HEAD_RULE_THICK_TOP = LABEL_H - 9.5          
HEAD_TEXT_BASELINE = Y_HEAD + 2.2            

QR_BOTTOM = 1.0
QR_SIDE = Y_META - QR_BOTTOM - 1.0
CODE_TEXT_X = PAD_X + QR_SIDE + 4.0

LABEL_SIZE = 2.6        
PO_QTY_MAX = 8.5        
META_SIZE = 3.4


def kid_deep_link(qc_item_id: Any) -> str:
    """二维码编的内容:质检台的**子件页**(`?kid=<点数行 id>`,拍板 6)。

    走门户路由,不走 H5 直链 —— 直链绕开外壳(无导航、无登录跳转),用户否决过。
    外壳的 buildFrameSrc 会把路由 query 透传进 iframe 的 search,工作台启动时读 `kid`。
    扫码侧(`qc-workbench.html` 的 `kidIdFromCode`)按 `[?&]kid=(\\d+)` 取,两边一起改。

    `portal_base_url` 没配时回空串 —— 调用方不画码、其余照印(同异常标签的承诺)。
    """
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if not base:
        return ""
    return "%s/#/warehouse-qc/workbench?kid=%s" % (base, qc_item_id)


def _two_lines(text: str, font: str, size: float, max_w: float) -> List[str]:
    """折成最多两行,放不下时第二行**看得见地**截断。

    🔴 不能直接用 `_fit` 回来的行:它找不到装得进的字号时兜底回**不折行的整串**,
       画出去就冲出纸边(异常标签那份文件栽过四次)。
    """
    lines = _wrap(text, font, size, max_w, 10 ** 6) or [text]
    if len(lines) <= 2:
        return lines
    return [lines[0], _clip_text("".join(lines[1:]), font, size, max_w)]


def _kv(c: canvas.Canvas, x: float, y: float, label: str, value: str,
        size: float, max_x: float) -> float:
    """「灰色小标签 + 值」画在一行上,返回画完之后的 x。

    🔴 **不拼成一串再画** —— 串里混进一个中文字符,整串就走 CID 中文字体,而它给拉丁
       字符排全角宽(qc/pdf._dims 的红字):「PTP-7」会印成「P T P - 7」。
    """
    lf = _font_for(label)
    lsize = min(size, LABEL_SIZE + 0.4)
    if x + _text_w(label, lf, lsize) > max_x:
        return x                   
    _text(c, x, y, label, lf, lsize, color=GREY)
    x += _text_w(label, lf, lsize) + 1.2
    vf = _font_for(value)
    v = _clip_text(value, vf, size, max(max_x - x, 0.0))
    _text(c, x, y, v, vf, size)
    return x + _text_w(v, vf, size)


def _draw_one(c: canvas.Canvas, k: Dict[str, Any], printed_at: datetime) -> None:
    """画一张。PDF 坐标原点在左下角,从上往下 = y 递减;每一带都用游标往下排。"""
    right = LABEL_W - PAD_X

    
    
    
    _text(c, PAD_X, LABEL_H - 6.5, "子件", _font_for("子件"), 3.6)
    _text(c, PAD_X + _text_w("子件", _font_for("子件"), 3.6) + 3.0, LABEL_H - 6.5,
          "所属组合品", _font_for("所属组合品"), 3.0, color=GREY)
    c.saveState()
    c.setFillColor(black)
    c.rect(PAD_X * MM, HEAD_RULE_THICK_TOP * MM, INNER_W * MM,
           HEAD_RULE_THICK_H * MM, stroke=0, fill=1)
    c.rect(PAD_X * MM, Y_HEAD * MM, INNER_W * MM, HEAD_RULE_THIN_H * MM,
           stroke=0, fill=1)
    c.restoreState()

    target = str(k.get("target_sku") or "-")
    tf = _font_for(target)
    tsize, tlines = _fit(target, tf, INNER_W, 11.0, max_mm=9.0, min_mm=5.0, max_lines=1)
    _text(c, PAD_X, HEAD_TEXT_BASELINE, _clip_text(tlines[0], tf, tsize, INNER_W), tf, tsize)

    
    name = str(k.get("product_name") or "").strip()
    if name:
        nf = _font_for(name)
        nsize, _ = _fit(name, nf, INNER_W, NAME_H - 2.0, max_mm=3.8, min_mm=2.6,
                        max_lines=2, line_h=1.25)
        cur = Y_HEAD - 1.0 - nsize * _ASCENT_RATIO
        for ln in _two_lines(name, nf, nsize, INNER_W):
            _text(c, PAD_X, cur, ln, nf, nsize)
            cur -= nsize * 1.25
    _line(c, PAD_X, Y_NAME, right, Y_NAME)

    
    cur = Y_NAME - 0.8 - LABEL_SIZE * _ASCENT_RATIO
    _text(c, PAD_X, cur, "SKU", _font_for("SKU"), LABEL_SIZE, color=GREY)
    sku = str(k.get("sku") or "-")
    sf = _font_for(sku)
    ssize, slines = _fit(sku, sf, INNER_W, 16.5, max_mm=15.0, min_mm=4.0, max_lines=1)
    cur -= LABEL_SIZE * _DESCENT_RATIO + 1.0 + ssize * _ASCENT_RATIO
    _text(c, PAD_X, cur, _clip_text(slines[0], sf, ssize, INNER_W), sf, ssize)
    cur -= ssize * _DESCENT_RATIO + 1.0
    _line(c, PAD_X, cur, right, cur)

    cur -= 1.0 + LABEL_SIZE * _ASCENT_RATIO
    qty_label = "采购数量"
    qlf = _font_for(qty_label)
    raw_qty = k.get("quantity_expected")
    qty = str(raw_qty) if raw_qty else "-"      
    qf = _font_for(qty)
    qty_w = max(_text_w(qty, qf, PO_QTY_MAX), _text_w(qty_label, qlf, LABEL_SIZE))
    _text(c, PAD_X, cur, "采购单", _font_for("采购单"), LABEL_SIZE, color=GREY)
    _text(c, right - _text_w(qty_label, qlf, LABEL_SIZE), cur, qty_label, qlf,
          LABEL_SIZE, color=GREY)

    po = str(k.get("order_sn") or "-")
    pf = _font_for(po)
    po_w = INNER_W - qty_w - 6.0
    psize, plines = _fit(po, pf, po_w, 9.5, max_mm=PO_QTY_MAX, min_mm=3.0, max_lines=1)
    cur -= LABEL_SIZE * _DESCENT_RATIO + 1.0 + PO_QTY_MAX * _ASCENT_RATIO
    _text(c, PAD_X, cur, _clip_text(plines[0], pf, psize, po_w), pf, psize)
    _text(c, right - _text_w(qty, qf, PO_QTY_MAX), cur, qty, qf, PO_QTY_MAX)
    
    if cur - PO_QTY_MAX * _DESCENT_RATIO < Y_BODY:
        raise ValueError("子件标签主体排不下 —— 哪次改动把带高调小了,或字号调大了")
    _line(c, PAD_X, Y_BODY, right, Y_BODY)

    
    cur = Y_BODY - 0.8 - META_SIZE * _ASCENT_RATIO
    wh = str(k.get("warehouse_name") or "").strip()
    
    ptp_max = PAD_X + INNER_W * 0.6 if wh else right
    x = _kv(c, PAD_X, cur, "加工计划", str(k.get("ptp_sn") or "-"), META_SIZE, ptp_max)
    if wh:
        _kv(c, x + 4.0, cur, "目的仓", wh, META_SIZE, right)
    cur -= META_SIZE * _DESCENT_RATIO + 0.8 + LABEL_SIZE * _ASCENT_RATIO
    
    _kv(c, PAD_X, cur, "打印", printed_at.strftime("%m-%d %H:%M"), LABEL_SIZE, right)

    
    link = kid_deep_link(k.get("id"))
    if link:
        _draw_qr(c, link, PAD_X, QR_BOTTOM, QR_SIDE)

    
    company = " ".join(str(k.get("logistics_company") or "").split()) or "未记录"
    company_base = Y_META - 1.0 - META_SIZE * _ASCENT_RATIO
    _kv(c, CODE_TEXT_X, company_base, "快递公司", company, META_SIZE, right)

    no = str(k.get("logistics_no") or "-")
    nf = _font_for(no)
    tw = right - CODE_TEXT_X
    nsize, nlines = _fit(no, nf, tw, 9.0, max_mm=7.0, min_mm=3.0, max_lines=1)
    block = LABEL_SIZE + 1.0 + nsize
    top = QR_BOTTOM + QR_SIDE / 2.0 + block / 2.0
    lab = "物流单号"
    lab_base = top - LABEL_SIZE * _ASCENT_RATIO
    _text(c, CODE_TEXT_X, lab_base, lab, _font_for(lab), LABEL_SIZE, color=GREY)
    num_base = lab_base - LABEL_SIZE * _DESCENT_RATIO - 1.0 - nsize * _ASCENT_RATIO
    _text(c, CODE_TEXT_X, num_base, _clip_text(nlines[0], nf, nsize, tw), nf, nsize)


def build_pdf(kids: List[Dict[str, Any]]) -> bytes:
    """一份 PDF,每个子件一页。打印时间对整份取同一个 now(跨秒也不会一张一个样)。"""
    _ensure_fonts()
    printed_at = datetime.now()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(LABEL_W * MM, LABEL_H * MM))
    for k in kids:
        _draw_one(c, k, printed_at)
        c.showPage()
    c.save()
    return buf.getvalue()
