"""壹壹 —— 影刀 process37。逐格对照规格 §5.2.8,行号 / 列号 / 文案一个都别改。

抬头:B1 fba_code、B3 仓库代码、B4:B12 仓库地址九格(地址表 B,'',C,D,'',F,G,H,I —— 第 2、5 格是硬编码空串,
     源表 E 列整个跳过)、B16 总箱数。
明细:第 18 行起,外层按箱、内层按 SKU;A 货箱编号,G~P 十列(坤元九列 + 销售链接),Q 图;
     每箱首行 C 箱重、D 长、E 宽、F 高;跑完 B16 总箱数。
★ 壹壹**没有**币种分支、不校验发货国家(规格核验:迅捷 / 美邦 / 八稳 / 袋你飞 / 壹壹五家都没有),
  发货国家只当海关表 sheet 名用 —— 那是引擎的事,这里不写币种、不抛国家错误;模板 F12 预印的「USD」原样留着。
★ 壹壹不写 VAT、不写 refID、不写渠道:B2「服务*」那格影刀有一组被停用的块(与迅捷写 C2 同构),
  现网没人填,规格要求上线前向业务确认,这里照现网**不写**。
  模板 F10「VAT号*」/ F11「EORI号*」标必填但影刀不写(ctx.vat_row 有值也不落,是有意留空),
  与 B2 一起上线前向业务确认;F1~F5 预印「否」、F6「普通报关」、F12「USD」、F15「深圳集散中心」是模板常量,程序不碰。
★ 图片是浮动图(影刀「单元格填充图片」row_height=30 / colnum_width=20),不是 DISPIMG:
  只往 sink 登记 Q{row},格子本身不写公式;抠不到图时同一格写「sku：{sku}图片缺失！」(全角冒号)。
★ 影刀有三处「算了 / 读了没写」的死变量(申报总价、单件重量、refID),这里不写,与产物一致。
★ 仓库代码有值但地址表查不到:影刀只写 B4「地址信息缺失！！！」、B5~B12 不动;仓库代码为 None 时
  B3「数据缺失」+ B4 同一句 —— 两条异常分支落点一样,这里合成一个 else。

置信度:规格表逐格全部 high。「核验补充」里两条 low 都不落在本文件的格子上 ——
  ① 箱列收缩循环的语义(plan_parser 负责,本文件只消费 plan.boxes);
  ② 海关表 I 列申报单价读回来是公式串还是计算值(params 负责,本文件把 customs.unit_price 原样写进 I 列)。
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
    missing_hs_text,
    missing_image_text,
    write,
    write_row,
)

DATA_START_ROW = 18


_ADDRESS_INDEXES = (1, None, 2, 3, None, 5, 6, 7, 8)

_IMAGE_COL_WIDTH = 20
_IMAGE_ROW_HEIGHT = 30


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    write(ws, "B1", ctx.fba_code)
    write(ws, "B3", ctx.warehouse_code or MISSING_DATA)
    if ctx.warehouse_code and ctx.warehouse_row:
        row = list(ctx.warehouse_row)
        for offset, index in enumerate(_ADDRESS_INDEXES):
            if index is None:
                value = ""   
            else:
                value = row[index] if index < len(row) else None
            write(ws, f"B{4 + offset}", value)
    else:
        
        write(ws, "B4", MISSING_ADDRESS)

    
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
                        int(qty),
                        customs.material,
                        customs.hs_code,
                        "家用",
                        "无",
                        "无",
                        customs.sale_url,
                    ],
                )
                image = ctx.resolve_image(customs)
                if image is not None:
                    sink.floating_image(f"Q{row}", image, _IMAGE_COL_WIDTH, _IMAGE_ROW_HEIGHT)
                else:
                    write(ws, f"Q{row}", missing_image_text(sku))
                    stats.missing_images += 1
            row += 1
            stats.rows += 1
        
        write(ws, f"C{box_start}", box.weight_kg)
        write_row(ws, box_start, "D", [box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "B16", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-壹壹-不带电-{N}箱-{MM.DD}.xlsx` —— 「壹壹」「不带电」都是写死的字面量。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-壹壹-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


YIYI = VendorTemplate(
    key="yiyi",
    display="壹壹",
    template_file="壹壹发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=True,
)
