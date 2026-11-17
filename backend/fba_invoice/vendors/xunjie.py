"""迅捷 —— 影刀 process24(亨源顺 process22 的复制体,整体右移一列)。逐格对照规格 §5.2.5,行号 / 列号 / 文案一个都别改。

抬头:C1 fba_code、C2 渠道标准名(N3 去半角空格后按清单子串命中)或「获取失败！」、C3 仓库代码或「地址获取失败！」、
     C4:C12 仓库地址九格(地址表 B,空,C,D,空,F,G,H,I —— 中间插两个空串占位,跳过 E 列)。
明细:第 18 行起(17 行是表头),外层按箱、内层按 SKU;A 货箱编号,G~R 十二列(P 固定空串、Q 固定「否」),
     B 列「亚马逊追踪码」不写;每箱首行 C 箱重、D 长、E 宽、F 高;跑完 C16 总箱数。
★ 迅捷不写币种(C15 那格空着,A15 是模板自带的「申报币种*」标签)、不写 VAT / EORI(影刀把 VAT 查表块整段注释掉了),
  也没有包税 / 递延 / 带电分支;
  发货国家在这家只当海关表 sheet 名用,这里不校验 —— 所以没有 currency_for,国家超出四国也照样产出。
★ 不写图:影刀把取图 / 插图整段注释掉了,P 列只留一个空串占位;has_images=False,resolve_image 根本不调。
★ 影刀 C2 调的是 hengyuanshun 模块(规格判定为错配:迅捷自己的渠道名永远命中不了,C2 永远是「获取失败！」)。
  这里**不照抄这个 bug**,按迅捷自己的清单匹配;清单先做成模块常量 LOGISTICS_CHANNELS,做成可配置表要动引擎,留给主线程。
★ 文件名里「迅捷」「不带电」都是写死的,中段不用 N3(与坤元 / 美邦不同)。
★ 规格「规则与坑」:某箱一个 SKU 都没有时影刀会让箱规被下一箱覆盖且 C16 照数 —— 这里显式抛 TemplateError
  (plan_parser 其实已经拒绝空箱,这是双保险)。
★ 仓库代码的两条边界规格没定义,这里显式选边(与亨源顺同款,迅捷是它的复制体),都是**有意偏离**:
  - 空串:影刀判的是 `!= None`,空串会原样写进 C3 再去查地址表;引擎 `request.warehouse_code or None` 已把空串
    归一成 None,这里 truthiness 判断与之一致,空串同样按缺失处理、C3 写「地址获取失败！」并跳过 C4:C12。
  - 有代码但地址表查不到:影刀拿 None 当行号读表,整张发票中途夭折,规格里没有这条的任何写入定义。这里 C3 照写
    代码、C4 写 base.MISSING_ADDRESS「地址信息缺失！！！」(与坤元 / 亨源顺同一套公共缺失文案)、C5:C12 留空,
    发票照样产出。「地址获取失败！」只属于 C3,不往 C4 写。
★ 置信度:规格 §5.2.5 表内全部 high,没有 low 格。两处要留意:
  - C2 的渠道清单内容只有规格转述的一条(影刀 xunjie.py:14-16「欧洲空派-B(特快服务)」,半角括号),没见到源码;
  - C4:C12 的取值顺序 §5.1 标 medium、§5.2.5 逐格标 high,两处一致,按 §5.2.5 写。
"""
from __future__ import annotations

from typing import Optional

from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    MISSING_ADDRESS,
    FillStats,
    ImageSink,
    InvoiceContext,
    TemplateError,
    VendorTemplate,
    box_id,
    box_lines,
    missing_hs_text,
    write,
    write_row,
)


LOGISTICS_CHANNELS = ("欧洲空派-B(特快服务)",)



_BRACKETS = str.maketrans({"（": "(", "）": ")"})
CHANNEL_NOT_FOUND = "获取失败！"
ADDRESS_NOT_FOUND = "地址获取失败！"
DATA_START_ROW = 18

_ADDRESS_INDEXES = (1, None, 2, 3, None, 5, 6, 7, 8)


def extract_logistics_channel(value: object) -> Optional[str]:
    """影刀 hengyuanshun.extract_logistics_channel 的语义,换成迅捷自己的清单。

    str() 后**只去半角空格**(全角空格 / 换行 / 制表符都不处理),按清单顺序找子串,
    先命中先返回**清单里的标准名**(不是 N3 原文);都不命中返回 None。
    ★ 影刀先 str() 再匹配,N3 为空时是 "None" 也命中不了;这里对 None 直接当空串,结果一样。
    """
    text = "" if value is None else str(value).replace(" ", "").translate(_BRACKETS)
    for channel in LOGISTICS_CHANNELS:
        if channel.translate(_BRACKETS) in text:
            return channel
    return None


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    
    stats = FillStats()

    
    write(ws, "C1", ctx.fba_code)
    write(ws, "C2", extract_logistics_channel(ctx.channel_raw) or CHANNEL_NOT_FOUND)
    if ctx.warehouse_code:   
        write(ws, "C3", ctx.warehouse_code)
        if ctx.warehouse_row:
            row = list(ctx.warehouse_row)
            for offset, index in enumerate(_ADDRESS_INDEXES):
                if index is None:
                    value: object = ""
                else:
                    value = row[index] if index < len(row) else None
                write(ws, f"C{4 + offset}", value)
        else:
            
            write(ws, "C4", MISSING_ADDRESS)
    else:
        
        write(ws, "C3", ADDRESS_NOT_FOUND)

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        if not lines:
            raise TemplateError(f"第 {box.number} 箱里一个 SKU 都没有,发票没有生成")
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
                        "",          
                        "否",        
                        customs.sale_url,
                    ],
                )
            row += 1
            stats.rows += 1
        
        write_row(ws, box_start, "C", [box.weight_kg, box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "C16", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-迅捷-不带电-{N}箱-{MM.DD}.xlsx` —— 「迅捷」「不带电」写死,中段不用 N3。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-迅捷-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


XUNJIE = VendorTemplate(
    key="xunjie",
    display="迅捷",
    template_file="迅捷发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=False,
)
