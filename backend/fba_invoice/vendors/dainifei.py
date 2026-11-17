"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Optional

from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    CustomsRow,
    FillStats,
    ImageSink,
    InvoiceContext,
    VendorTemplate,
    box_lines,
    write,
    write_row,
)

DATA_START_ROW = 5

_BOX_MERGE_COLUMNS = ("L", "N", "P", "Q", "R", "S")


def missing_hs_text(sku: str) -> str:
    """影刀 process36.py:151:"此SKU：" + sku + "在海关编码表中不存在！\\n请手动填写数据！"。

    ★ 源码里是 "\\\\n",写进格子的是反斜杠 + n 两个字符,不是换行;冒号全角。与 base.missing_hs_text 不是一回事。
    """
    return f"此SKU：{sku}在海关编码表中不存在！\\n请手动填写数据！"


def declared_price(customs: CustomsRow) -> object:
    """See the collaboration README for environment and data scope."""
    return customs.unit_price


def total_price(unit_price: object, qty: int) -> Optional[float]:
    """货物总价 = float(申报单价) * int(个数),Python 浮点乘法不四舍五入。单价为空时留空(影刀会炸,有意偏离)。"""
    if unit_price is None or unit_price == "":
        return None
    return float(unit_price) * int(qty)


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        if not lines:
            continue
        box_start = row
        for sku, _msku, qty in lines:
            customs = ctx.customs.get(sku)
            if customs is None:
                write(ws, f"D{row}", missing_hs_text(sku))
                write(ws, f"M{row}", qty)
                stats.missing_hs += 1
            else:
                price = declared_price(customs)      
                write_row(
                    ws,
                    row,
                    "A",
                    [
                        ctx.warehouse_code,          
                        ctx.fba_code,                
                        "",                          
                        customs.hs_code,             
                        customs.name_cn,             
                        customs.name_en,             
                        "",                          
                        "",                          
                        customs.material,            
                        "N",                         
                        "N",                         
                        "",                          
                        qty,                         
                        "",                          
                        "",                          
                        "",                          
                        "",                          
                        "",                          
                        "",                          
                        "",                          
                        "买单",                       
                        "AUD",                       
                        total_price(price, qty),     
                        price,                       
                        customs.sale_url,            
                    ],
                )
            ws[f"D{row}"].number_format = "@"
            row += 1
            stats.rows += 1
        
        write(ws, f"L{box_start}", 1)
        write(ws, f"N{box_start}", box.weight_kg)
        write_row(ws, box_start, "P", [box.length_cm, box.width_cm, box.height_cm])
        write(ws, f"S{box_start}", box.height_cm * box.width_cm * box.length_cm)
        box_end = row - 1
        if box_end > box_start:
            for column in _BOX_MERGE_COLUMNS:
                ws.merge_cells(f"{column}{box_start}:{column}{box_end}")
        stats.boxes += 1

    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-袋你飞-不带电-{N}箱-{MM.DD}.xlsx` —— 服务商段和「不带电」都是写死的,不看 N3。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-袋你飞-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


DAINIFEI = VendorTemplate(
    key="dainifei",
    display="袋你飞",
    template_file="袋你飞发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=False,
)
