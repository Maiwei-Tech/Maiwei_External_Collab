"""坤元 —— 影刀 process18。逐格对照规格 §5.2.3,行号 / 列号 / 文案一个都别改。

抬头:F7 币种、B1 fba_code、B2 渠道代码(N3 最后一个「-」之后)、B3 仓库代码、B4 fba_code(再写一遍)、
     B5 refID、B6:B12 仓库地址七格连排(地址表 B,C,D,F,G,H,I 列,跳过 E)、F8 VAT。
明细:第 17 行起,外层按箱、内层按 SKU;A 货箱编号,F~N 九列,O 图,P 销售链接;
     每箱首行 B 箱重、C 长、D 宽、E 高;跑完 B15 总箱数。
★ 坤元没有包税 / 递延 / 带电分支,币种使用公共目的国映射,未配置时标出待补填;文件名里「不带电」是写死的。
★ 影刀有两处「算了没写」的死变量(申报总价、单件重量),这里不写,与产物一致。
"""
from __future__ import annotations

from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    MISSING_ADDRESS,
    MISSING_DATA,
    FillStats,
    ImageSink,
    InvoiceContext,
    VendorTemplate,
    box_id,
    box_lines,
    currency_for,
    missing_hs_text,
    missing_image_text,
    write,
    write_row,
)

DATA_START_ROW = 17

_ADDRESS_INDEXES = (1, 2, 3, 5, 6, 7, 8)


def keep_after_last_dash(value: object) -> str:
    """影刀 kunyuan.keep_after_last_dash:转 str 后只留最后一个「-」之后的部分;没有「-」原样返回。

    ★ 影刀先 str() 再判断,N3 为空时 B2 会落成字符串 "None";这里对 None 留空,是有意的偏离。
    """
    if value is None:
        return ""
    text = str(value)
    return text.rsplit("-", 1)[-1] if "-" in text else text


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    write(ws, "F7", currency_for(ctx.country))
    write(ws, "B1", ctx.fba_code)
    write(ws, "B2", keep_after_last_dash(ctx.channel_raw))
    write(ws, "B3", ctx.warehouse_code or MISSING_DATA)
    write(ws, "B4", ctx.fba_code)
    write(ws, "B5", ctx.reference_id or MISSING_DATA)
    if ctx.warehouse_code and ctx.warehouse_row:
        row = list(ctx.warehouse_row)
        for offset, index in enumerate(_ADDRESS_INDEXES):
            write(ws, f"B{6 + offset}", row[index] if index < len(row) else None)
    else:
        
        
        write(ws, "B6", MISSING_ADDRESS)
    if ctx.vat_row and len(ctx.vat_row) > 1:
        write(ws, "F8", ctx.vat_row[1])

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        box_start = row
        for sku, _msku, qty in lines:
            customs = ctx.customs.get(sku)
            write(ws, f"A{row}", box_id(ctx.fba_code, serial))
            if customs is None:
                write(ws, f"F{row}", missing_hs_text(sku))
                write(ws, f"I{row}", qty)
                stats.missing_hs += 1
            else:
                write_row(
                    ws,
                    row,
                    "F",
                    [
                        customs.name_en,
                        customs.name_cn,
                        customs.unit_price,
                        int(qty),
                        customs.material,
                        customs.hs_code,
                        "家用",
                        "无",
                        "无",
                    ],
                )
                image = ctx.resolve_image(customs)
                if image is not None:
                    write(ws, f"O{row}", sink.cell_image(f"O{row}", image))
                else:
                    write(ws, f"O{row}", missing_image_text(sku))
                    stats.missing_images += 1
                write(ws, f"P{row}", customs.sale_url)
            row += 1
            stats.rows += 1
        
        write(ws, f"B{box_start}", box.weight_kg)
        write_row(ws, box_start, "C", [box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "B15", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-{N3 原文}-不带电-{N}箱-{MM.DD}.xlsx` —— 用 N3 原值,不是 B2 那个清洗值。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-{ctx.channel_raw}-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


KUNYUAN = VendorTemplate(
    key="kunyuan",
    display="坤元",
    template_file="坤元发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=True,
)
