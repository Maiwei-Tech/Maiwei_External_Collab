"""八稳 —— 影刀 process35(块名「八稳-不合并版」)。逐格对照规格 §5.2.4,行号 / 列号 / 文案一个都别改。

抬头:D1 渠道(N3 → clean_str:去掉全部空白,再剥掉开头的「八稳空派」+ 一个连字符)、B3 仓库代码、B14 总箱数。
     ★ 八稳不查仓库地址汇总表、不读 VAT、没有币种 / 包税 / 递延分支 —— 抬头就这三格,别凭别家经验补字段。
明细:第 16 行起,外层按箱、内层按 SKU,行号跨箱连续(「不合并版」= 同一 SKU 出现在几箱就写几行);
     H~V 十五列(★ H 写的是 msku,不是 sku)、W 图;缺 HS 只写 H / I / Q 三格,其余留空等人工补。
每箱:货箱编号 A、箱重 D、长宽高 E/F/G 只写在这一箱的**首行**(不是每行都写),
     写完把 A/D/E/F/G 五列在本箱行区间纵向合并(ws.merge_cells)。
★ 影刀「读了没写」的死变量(销售链接 H 列、单件重量 J 列、refID)这里不写,与产物一致 —— P 列销售链接留空。
★ 缺 HS 文案里的 `\\n` 是字面反斜杠 + n 两个字符(影刀源码写的是 \\\\n),不是换行;冒号是全角。
★ 单行箱不发合并:WPS 合并单格是 no-op,而 openpyxl 写出 `A16:A16` 会让 Excel 打开时报「修复」。
★ 海关表 K 列(单位)/ L 列(采购单价)走 base.CustomsRow 的 `unit` / `purchase_price`。

low 置信度(规格标 low,原样列出):
- 影刀写 H~V 十五列时带 write_as_text_cols="N"(把 N 列设成文本格式)。规格判断这是从老版 process23 遗留的
  bug:老版起始列是 G,N 恰好落在海关编码上;现在起始列 H,N 是常量 'for home use',海关编码在 O。
  这里不给 N 列设文本格式 —— 值逐字一样,只是没有 number_format="@"。
"""
from __future__ import annotations

from typing import Optional, Set

from openpyxl.comments import Comment
from openpyxl.worksheet.worksheet import Worksheet

from .base import (
    MISSING_DATA,
    FillStats,
    ImageSink,
    InvoiceContext,
    VendorTemplate,
    box_id,
    box_lines,
    missing_image_text,
    write,
    write_row,
)

DATA_START_ROW = 16
CHANNEL_PREFIX = "八稳空派"

DASHES = "-－‐‑‒–—―−ー~～"

_BOX_MERGE_COLUMNS = ("A", "D", "E", "F", "G")


def clean_str(value: object) -> object:
    """影刀 bawen.clean_str:先 `"".join(s.split())` 去掉所有空白;再若以「八稳空派」开头且紧跟的那个字符
    落在 DASHES 里,就从 len("八稳空派")+1 处截断(去掉前缀 + 那一个连字符)。

    影刀的调用整段包在 try/except 里,异常时回退成未清洗的原值;这里对 None 直接留空,是有意的偏离。
    """
    if value is None:
        return ""
    try:
        text = "".join(str(value).split())
        if text.startswith(CHANNEL_PREFIX) and len(text) > len(CHANNEL_PREFIX) and text[len(CHANNEL_PREFIX)] in DASHES:
            return text[len(CHANNEL_PREFIX) + 1:]
        return text
    except Exception:
        return value


def missing_hs_text_bawen(sku: str) -> str:
    """八稳自己的缺 HS 文案(与 base.missing_hs_text 不同:「此SKU：」全角冒号,中间是字面 `\\n`)。"""
    return f"此SKU：{sku}在海关编码表中不存在！\\n请手动填写数据！"


CHANNEL_LIST_SHEET = "渠道名称列表"


def channel_options(ws: Worksheet) -> Optional[Set[str]]:
    """See the collaboration README for environment and data scope."""
    workbook = ws.parent
    if workbook is None or CHANNEL_LIST_SHEET not in workbook.sheetnames:
        return None
    return {
        str(cell.value).strip()
        for cell in workbook[CHANNEL_LIST_SHEET]["A"]
        if cell.value is not None and str(cell.value).strip()
    }


def channel_listed(root, value: object) -> Optional[bool]:
    """给「读取并检查」用:这个渠道名在八稳模板的下拉里吗。模板读不到 / 没有列表 sheet → None。"""
    from openpyxl import load_workbook

    from .. import params

    workbook = load_workbook(params.find_template(root, BAWEN.template_file), read_only=True)
    try:
        if CHANNEL_LIST_SHEET not in workbook.sheetnames:
            return None
        options = {
            str(row[0]).strip()
            for row in workbook[CHANNEL_LIST_SHEET].iter_rows(min_col=1, max_col=1, values_only=True)
            if row[0] is not None and str(row[0]).strip()
        }
        return str(value or "").strip() in options
    finally:
        workbook.close()


def _flag_unlisted_channel(ws: Worksheet, channel: object, stats: FillStats) -> None:
    """See the collaboration README for environment and data scope."""
    options = channel_options(ws)
    if options is None or str(channel or "").strip() in options:
        return
    stats.notes.append(f"D1 渠道名「{channel}」不在八稳的下拉列表里,要从下拉里手选一个")
    ws["D1"].comment = Comment(
        f"「{channel}」不在八稳的渠道下拉里,请从下拉选一个(普货/带电、卡派/快递派)。", "门户"
    )


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    channel = clean_str(ctx.channel_raw)
    write(ws, "D1", channel)
    _flag_unlisted_channel(ws, channel, stats)
    write(ws, "B3", ctx.warehouse_code or MISSING_DATA)

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        box_start = row   
        for sku, msku, qty in lines:
            customs = ctx.customs.get(sku)
            if customs is None:
                
                write(ws, f"H{row}", msku)
                write(ws, f"I{row}", missing_hs_text_bawen(sku))
                write(ws, f"Q{row}", qty)
                stats.missing_hs += 1
            else:
                write_row(
                    ws,
                    row,
                    "H",
                    [
                        msku,                                     
                        customs.name_en,                          
                        customs.name_cn,                          
                        "无",                                     
                        "无",                                     
                        customs.material,                         
                        "for home use",                           
                        
                        
                        
                        customs.hs_code,
                        "",                                       
                        qty,                                      
                        customs.unit,                             
                        "",                                       
                        "否",                                     
                        customs.purchase_price,                   
                        customs.unit_price,                       
                    ],
                )
                image = ctx.resolve_image(customs)
                if image is not None:
                    write(ws, f"W{row}", sink.cell_image(f"W{row}", image))
                else:
                    write(ws, f"W{row}", missing_image_text(sku))   
                    stats.missing_images += 1
            row += 1
            stats.rows += 1

        
        
        write(ws, f"A{box_start}", box_id(ctx.fba_code, serial))
        write(ws, f"D{box_start}", box.weight_kg)
        write_row(ws, box_start, "E", [box.length_cm, box.width_cm, box.height_cm])
        box_end = row - 1   
        if box_end > box_start:
            for column in _BOX_MERGE_COLUMNS:
                ws.merge_cells(f"{column}{box_start}:{column}{box_end}")
        stats.boxes += 1

    write(ws, "B14", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-八稳空派-不带电-{N}箱-{MM.DD}.xlsx` —— 「八稳空派」「不带电」是写死的,不来自 D1。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-八稳空派-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


BAWEN = VendorTemplate(
    key="bawen",
    display="八稳",
    template_file="八稳空派发票表模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=True,
)
