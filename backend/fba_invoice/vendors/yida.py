"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    FillStats,
    ImageSink,
    InvoiceContext,
    VendorTemplate,
    box_id,
    box_lines,
    currency_for,
    missing_hs_text,
    num_text,
    write,
    write_row,
)

DATA_START_ROW = 7

MISSING_DATA_BANG = "数据缺失！"

PRODUCTS = ("欧洲包税B1线(CN)", "英国PVA递延B3线(CN)")
PRODUCT_NOT_FOUND = "产品获取失败"
BRAND = "无"
USAGE = "for home use"


def extract_logistics_channel(value: object) -> str:
    """影刀 yida.extract_logistics_channel:N3 原文和候选都去掉空格后做子串包含,命中返回候选原文;
    都不命中返回「产品获取失败」(会原样写进 C4,流程照常继续)。None 同样落到「产品获取失败」。
    """
    text = str(value if value is not None else "").replace(" ", "")
    for product in PRODUCTS:
        if product.replace(" ", "") in text:
            return product
    return PRODUCT_NOT_FOUND


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()
    
    currency = currency_for(ctx.country, chinese=True)

    
    write(ws, "C3", ctx.fba_code)
    write(ws, "J3", ctx.reference_id or MISSING_DATA_BANG)
    write(ws, "N3", ctx.warehouse_code or MISSING_DATA_BANG)
    write(ws, "C4", extract_logistics_channel(ctx.channel_raw))
    
    write(
        ws, "F4",
        ctx.total_weight_raw if ctx.total_weight_raw is not None else round(ctx.plan.total_weight_kg, 3),
    )
    if ctx.total_volume_raw is not None:
        write(ws, "J4", ctx.total_volume_raw)
    if ctx.vat_row and len(ctx.vat_row) > 1:
        write(ws, "L4", ctx.vat_row[1])

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        box_start = row
        for sku, _msku, qty in lines:
            customs = ctx.customs.get(sku)
            write(ws, f"A{row}", box_id(ctx.fba_code, serial))
            if customs is None:
                
                write(ws, f"D{row}", missing_hs_text(sku))
                write(ws, f"J{row}", qty)
                stats.missing_hs += 1
            else:
                total = None if customs.unit_price is None else customs.unit_price * int(qty)
                write_row(
                    ws,
                    row,
                    "D",
                    [
                        customs.hs_code,
                        customs.name_cn,
                        customs.name_en,
                        BRAND,
                        customs.material,
                        USAGE,
                        qty,
                        customs.unit_weight,
                        currency,
                        customs.unit_price,
                        total,
                        box.number,
                        customs.sale_url,
                    ],
                )
            row += 1
            stats.rows += 1
        
        write(ws, f"B{box_start}", f"{num_text(box.length_cm)}*{num_text(box.width_cm)}*{num_text(box.height_cm)}")
        write(ws, f"C{box_start}", box.weight_kg)
        stats.boxes += 1

    write(ws, "F3", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-不带电-{N}箱-{MM.DD}.xlsx` —— 没有渠道段;「不带电」写死,不管货物带不带电。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


YIDA = VendorTemplate(
    key="yida",
    display="易达",
    template_file="易达发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=False,
)
