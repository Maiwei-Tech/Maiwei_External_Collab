"""亨源顺 —— 影刀 process22(process14 分发处已禁用,流程本身完整)。逐格对照规格 §5.2.9,行号 / 列号 / 文案一个都别改。

抬头:B1 fba_code、B2 标准渠道名(N3 去空格后在 59 条白名单里做子串包含、先命中先赢,全不中写「获取失败！」)、
     B3 仓库代码(None 写「地址获取失败！」)、B4:B12 仓库地址九格纵向铺(地址表 B,空,C,D,空,F,G,H,I ——
     第 2、5 格插空,跳过源表 E 列)、F10 VAT 表 B 列、F14 VAT 表 C 列(两格隔 4 行,九家里独一份)。
明细:第 18 行起,外层按箱、内层按 SKU;A 货箱编号,F~O 十列,P 图(DISPIMG 内嵌);
     每箱首行 B 箱重、C 长、D 宽、E 高;跑完 B16 总箱数。
★ 亨源顺没有币种格、也不校验发货国家(影刀 process22 没有币种分支):发货国家只用来选海关表 sheet,
  那一步在引擎 params 里做,这里任何国家都照出。
★ 不读海关表 J 列(单件重量);不做同 SKU 合并,一个「SKU×箱」一行;文件名里「不带电」是写死的。
★ 影刀两处没兜底,这里显式选边:
   - 仓库代码有值但地址表查不到:影刀拿 None 当行号去读表,整张发票中途夭折。这里 B3 照写代码、
     B4 写「地址信息缺失！！！」(与坤元同款),发票照样产出 —— 有意偏离。
   - VAT 未命中:影刀 F10 / F14 静默留空、不写任何文案;这里照抄。
★ B5 / B8 两个插空位影刀写的是 ''(WPS COM 写 '' 等于清空格子);openpyxl 写 '' 会留一个空字符串值,
  这里写 None,产物同样是空格子。
★ 规格里没有 low 置信度格子;唯一 medium 是「B4:B12 各格的业务含义」(公司名 / 街道 / 城市…只影响注释),
  取哪个索引是 high,照抄。
"""
from __future__ import annotations

from typing import Optional

from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    MISSING_ADDRESS,
    FillStats,
    ImageSink,
    InvoiceContext,
    VendorTemplate,
    box_id,
    box_lines,
    missing_hs_text,
    missing_image_text,
    write,
    write_row,
)

DATA_START_ROW = 18

CHANNEL_NOT_FOUND = "获取失败！"
ADDRESS_NOT_FOUND = "地址获取失败！"

_ADDRESS_INDEXES = (1, None, 2, 3, None, 5, 6, 7, 8)


LOGISTICS_CHANNELS = (
    "英国铁路限时达",
    "英国铁路-卡派直送递延",
    "英国铁路-卡派直送不包税",
    "英国铁路-卡派直送包税",
    "英国铁路-递延",
    "英国铁路-不包税",
    "英国铁路-包税",
    "英国空派普货-6日提",
    "英国空派经济线-普货",
    "英国空派-带电",
    "英国卡航-卡派直送递延",
    "英国卡航-卡派直送不包税",
    "英国卡航-卡派直送包税",
    "英国卡航-递延",
    "英国卡航-不包税",
    "英国卡航-包税",
    "英国海派-递延",
    "英国海派-不包税",
    "英国海派包税",
    "英国海卡-递延",
    "英国海卡-不包税",
    "英国海卡-包税",
    "欧洲铁路限时达",
    "欧洲铁路-卡派直送递延",
    "欧洲铁路-卡派直送包税",
    "欧洲铁路-经济线",
    "欧洲铁路-不包税",
    "欧洲空派-普货",
    "欧洲空派-带电",
    "德国空派-普货",
    "德国空派-带电",
    "欧洲空派-6日提",
    "欧洲卡航-卡派直送递延",
    "欧洲卡航-卡派直送包税",
    "欧洲卡航-递延",
    "欧洲卡航-包税",
    "欧洲海派-递延",
    "欧洲海派-包税",
    "欧洲海卡-递延",
    "欧洲海卡-包税",
    "美西直送",
    "美西OA海卡",
    "美森正班卡派包税",
    "美森加班卡派包税",
    "美森海派正班",
    "美森海派限时达",
    "合德卡派包税",
    "以星卡派包税",
    "盐田快船卡派包税",
    "盐田快船海派",
    "美东直航专线",
    "美东极速快卡",
    "萨凡纳直航卡派",
    "芝加哥直航卡派",
    "加拿大UPS快递",
    "香港UPS快递",
    "台湾UPS快递",
    "英国空派-普货递延",
    "英国空派-普货包税",
)


def extract_logistics_channel(value: object) -> Optional[str]:
    """影刀 hengyuanshun.extract_logistics_channel:str() 后去掉空格,按白名单顺序做「渠道名 ⊂ N3」的子串包含,
    命中返回**标准渠道名**(不是 N3 原文);全不中返回 None。

    ★ 影刀先 str() 再匹配,N3 为空会拿 "None" 去比,自然不命中;这里对 None 直接返回 None,结果一样(B2 都写「获取失败！」)。
    ★ 只做去空格,不做横线 / 全半角归一:「英国海派-包税」对不上白名单里的「英国海派包税」,照影刀。
    """
    if value is None:
        return None
    text = str(value).replace(" ", "")
    for channel in LOGISTICS_CHANNELS:
        if channel.replace(" ", "") in text:
            return channel
    return None


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    write(ws, "B1", ctx.fba_code)
    write(ws, "B2", extract_logistics_channel(ctx.channel_raw) or CHANNEL_NOT_FOUND)
    if ctx.warehouse_code:
        write(ws, "B3", ctx.warehouse_code)
        if ctx.warehouse_row:
            row = list(ctx.warehouse_row)
            for offset, index in enumerate(_ADDRESS_INDEXES):
                value = None if index is None or index >= len(row) else row[index]
                write(ws, f"B{4 + offset}", value)
        else:
            
            write(ws, "B4", MISSING_ADDRESS)
    else:
        
        write(ws, "B3", ADDRESS_NOT_FOUND)
    if ctx.vat_row:
        vat = list(ctx.vat_row)
        if len(vat) > 1:
            write(ws, "F10", vat[1])
        if len(vat) > 2:
            write(ws, "F14", vat[2])

    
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
                        qty,
                        customs.material,
                        customs.hs_code,
                        "for home use",
                        "无品牌",
                        "无型号",
                        customs.sale_url,
                    ],
                )
                image = ctx.resolve_image(customs)
                if image is not None:
                    write(ws, f"P{row}", sink.cell_image(f"P{row}", image))
                else:
                    write(ws, f"P{row}", missing_image_text(sku))
                    stats.missing_images += 1
            row += 1
            stats.rows += 1
        
        write_row(ws, box_start, "B", [box.weight_kg, box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "B16", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-{N3 原文}-不带电-{N}箱-{MM.DD}.xlsx` —— 用 N3 原值,不是 B2 那个标准渠道名。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-{ctx.channel_raw}-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


HENGYUANSHUN = VendorTemplate(
    key="hengyuanshun",
    display="亨源顺",
    template_file="亨源顺发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=True,
)
