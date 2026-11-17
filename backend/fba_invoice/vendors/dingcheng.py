"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Optional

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
    write,
    write_row,
)

DATA_START_ROW = 19

MISSING_WAREHOUSE = "地址抓取失败，请手动填写"



LOGISTICS_CHANNELS = (
    "EU-10D 欧洲10-15天（带电）-递延",
    "EU-10T 欧洲10-15天（带电）-包税",
    "EU-25D 欧洲25-35天（欧卡）-递延",
    "EU-25T 欧洲25-35天（欧卡）-包税",
    "EU-40D 欧洲40-55天（海派）-递延",
    "EU-40T 欧洲40-55天（海派）-包税",
    "EU-8D 欧洲8-12天（普货）",
    "EU-8T 欧洲8-12天（普货）-包税",
    "UK-10 英国8-12天（带电）-不包税",
    "UK-10P 英国8-12天（带电）-PVA递延",
    "UK-10T 英国8-12天（带电）-包税",
    "UK-20 英国20-25天（英卡）-不包税",
    "UK-20P 英国20-25天（英卡）-PVA递延",
    "UK-20T 英国20-25天（英卡）-包税",
    "UK-30 英国30天（海运限时达）-不包税",
    "UK-30P 英国30天（海运限时达）-PVA递延",
    "UK-30T 英国30天（海运限时达）-包税",
    "UK-35 英国35-50天（海快派）-不包税",
    "UK-35P 英国35-50天（海快派）-PVA递延",
    "UK-35T 英国35-50天（海快派）-包税",
    "UK-40 BHX4英国35-50天（海卡）-不包税",
    "UK-40P BHX4英国35-50天（海卡）-PVA递延",
    "UK-40T BHX4英国35-50天（海卡）-包税",
    "UK-5 英国5日签（普货）-不包税",
    "UK-5P 英国5日签（普货）-PVA递延",
    "UK-5T 英国5日签（普货）-包税",
    "UK-7 英国5-7天（普货）-不包税",
    "UK-7P 英国5-7天（普货）-PVA递延",
    "UK-7T 英国5-7天（普货）-包税",
    "UK-8 英国8-12天（普货）-不包税",
    "UK-8P 英国8-12天（普货）-PVA递延",
    "UK-8T 英国8-12天（普货）-包税",
    "US-13EX 美国CLX13天（半月提）- 海派 包税",
    "US-13TR 美国CLX13天（半月提）- 海卡 包税",
    "US-15EX 美国15天- 海派 包税",
    "US-15TR 美国15天- 海卡 包税",
    "US-17EX 美国17天（限时达）- 海派 包税",
    "US-17TR 美国17天（限时达）- 海卡 包税",
    "US-19EXC 美国19天（COSCO）- 海派 包税",
    "US-19EXE 美国19天（EMC）- 海派 包税",
    "US-19TRC 美国19天（COSCO）- 海卡 包税",
    "US-19TRE 美国19天（EMC）- 海卡 包税",
    "US-25EX 美国25天  (COSCO)  -海派 包税",
    "US-25TR 美国25天  (COSCO)  - 海卡 包税",
    "US-30TR9 US-30TR9美国专车 - 海卡 包税",
)


def extract_logistics_channel(value: object) -> Optional[str]:
    """影刀 dingcheng.extract_logistics_channel:两边都去掉半角空格后,拿**名单项**当子串去命中 N3 原文
    (方向别反),按名单顺序先中先赢,命中返回**名单原文(带空格)**;全不中返回 None。

    ★ 影刀先 str() 再比,None 会变成 "None" 去匹配 —— 反正匹配不上,结果同样是 None,这里行为一致。
    """
    text = str(value).replace(" ", "")
    for channel in LOGISTICS_CHANNELS:
        if channel.replace(" ", "") in text:
            return channel
    return None


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    write(ws, "B1", ctx.fba_code)
    write(ws, "B2", extract_logistics_channel(ctx.channel_raw))
    
    write(ws, "B4", ctx.warehouse_code or MISSING_WAREHOUSE)
    if ctx.destination_address and ctx.warehouse_row:
        
        for cell, index in (("B3", 1), ("B6", 2), ("B7", 3), ("B9", 5),
                            ("B10", 6), ("B11", 7), ("B12", 8)):
            write(ws, cell, ctx.warehouse_row[index])
    write(ws, "B15", currency_for(ctx.country))
    if ctx.vat_row:
        
        
        vat = list(ctx.vat_row) + [None] * 4
        write(ws, "J1", vat[1])
        write(ws, "J2", vat[2])
        write(ws, "J3", "")
        write(ws, "J4", vat[3])

    
    row = DATA_START_ROW
    
    for serial, box, lines in box_lines(ctx.plan):
        box_start = row
        for sku, _msku, qty in lines:
            customs = ctx.customs.get(sku)
            
            write(ws, f"A{row}", box_id(ctx.fba_code, serial))
            if customs is None:
                
                write(ws, f"G{row}", missing_hs_text(sku))
                write(ws, f"J{row}", qty)
                stats.missing_hs += 1
            else:
                write_row(
                    ws,
                    row,
                    "G",
                    [
                        customs.name_en,
                        customs.name_cn,
                        customs.unit_price,
                        qty,
                        customs.material,
                        customs.hs_code,
                        "for home use",
                        "无品牌",
                        "无型号",
                        customs.sale_url,
                        "不带电",
                        "不带磁",
                    ],
                )
            row += 1
            stats.rows += 1
        
        
        write_row(ws, box_start, "C", [box.weight_kg, box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "B17", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-鼎宸-不带电-{N}箱-{MM.DD}.xlsx` —— 服务商段、「不带电」都写死,不看 N3。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-鼎宸-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


DINGCHENG = VendorTemplate(
    key="dingcheng",
    display="鼎宸",
    template_file="鼎宸发票表模板_New.xlsx",
    fill=fill,
    filename=filename,
    has_images=False,
)
