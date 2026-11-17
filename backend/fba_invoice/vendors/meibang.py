"""美邦 —— 影刀 process25。逐格对照规格 §5.2.6,行号 / 列号 / 文案一个都别改。

抬头:B1 fba_code、B2 标准渠道全名(N3 原文在 115 条白名单里去空格做子串匹配,不中写「获取失败！」)、
     B3:B12 仓库地址十格纵排(地址表 B,'',C,D,A,'',F,'',H,I —— 插三个空串,A 列仓库代码落 B7「地址库编码」)、
     F10 VAT 号、F11 EORI(VAT 表 B / C 列)。
明细:第 17 行起,外层按箱、内层按 SKU;A 货箱编号,B~J 九列,O 销售链接(K~N 留给箱规);
     每箱首行 K 箱重、L 长、M 宽、N 高;跑完 B15 总箱数。
★ 美邦没有币种 / refID / 图片:发货国家只在引擎选海关表 sheet 时用,这里**不校验**,国家不对也不中止,
  每行都会落成「请手动填写数据！」(影刀同款,规格明说五家无币种分支的其中之一)。
★ B~J 的顺序是 [英文, 中文, **海关编码, 材质**, for home use, 无, 无, 数量, 单价] —— 海关编码排在材质前、
  数量单价在末尾,与坤元(单价、数量、材质、海关编码)完全不同,别照坤元的格子。数量不做 int(),照原值写。
★ 渠道白名单 115 条与影刀 meibang.LOGISTICS_CHANNELS 逐字一致(本机三份影刀 app 副本 md5 相同;
  模板「渠道」sheet A1:A115 也是同一份,无空格无重复)。影刀按列表顺序先命中先返回,EU-NTX / EU-NWH /
  EU-TX / EU-RX 四种会被短名吞掉;规格「规则与坑」要求门户改成最长匹配,这里照办 —— 这四种渠道的 B2
  与影刀产物**有意不一致**。
★ 文件名里「不带电」是写死的;中段用 N3 原文,不是 B2 那个标准名。
置信度:规格表逐格全部 high,没有 low 格子。
"""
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
    missing_hs_text,
    write,
    write_row,
)

DATA_START_ROW = 17
CHANNEL_FAILED = "获取失败！"        
ADDRESS_FAILED = "地址获取失败！"    

_ADDRESS_INDEXES = (1, None, 2, 3, 0, None, 5, None, 7, 8)


LOGISTICS_CHANNELS = (
    "英国空派快线普货包税DPD派送P0",
    "英国空派快线内电包税DPD派送P1",
    "英国空派纯电包税DPD派送P3",
    "英国空派快线普货自税DPD派送H0",
    "英国空派快线内电自税DPD派送H1",
    "英国空派纯电自税DPD派送H3",
    "英国空派特快普货自税DPD派送CS01",
    "英国空派特快普货包税DPD派送CS02",
    "英国海运包税DPD/FEDEX派送UK-W1",
    "英国海运自税DPD/FEDEX派送UK-W2",
    "英国海运自税卡派UK-WT",
    "英国海运包税卡派UK-WT1",
    "英国海运包税超大件UK-WL1",
    "英国海运自税超大件UK-WL",
    "欧盟海运自税DHL派送EU-NW1",
    "欧盟空派快线普货自税UPS派送EU-NQ0",
    "欧盟空派快线内电自税UPS派送EU-NQ1",
    "欧盟空派特快普货自税UPS派送EU-NCK0",
    "欧盟卡航自税UPS派送EU-NT",
    "欧盟卡航自税直送DTM2仓EEU-NTD1",
    "欧盟卡航自税直送HAJ1仓EEU-NTD2",
    "欧盟卡航自税直送WRO5仓EU-NTD3",
    "欧盟卡航自税直送FBA仓EU-NTD4",
    "欧盟卡航自税直送CDG7仓EU-NTD5",
    "欧盟卡航自税DHL派送EU-NT1",
    "欧盟卡航自税UPS派送EU-NTX",
    "欧盟海运自税UPS派送EU-NW",
    "欧盟海运自税直送DTM2仓EU-NWD1",
    "欧盟海运自税直送HAJ1仓EU-NWD2",
    "欧盟海运自税直送WRO5仓EU-NWD3",
    "欧盟空派快线普货包税UPS派送A0",
    "欧盟空派纯电包税UPS派送A3",
    "欧盟空派快线内电包税UPS派送A1",
    "欧盟空派特快普货包税UPS派送CK0",
    "欧盟卡派包税卡派EU-TK",
    "欧盟卡航包税UPS派送EU-T",
    "欧盟卡航包税直送DTM2仓EU-TD1",
    "欧盟卡航包税直送HAJ1仓EU-TD2",
    "欧盟卡航包税直送WRO5仓EU-TD3",
    "欧盟卡航包税直送FBA仓EU-TD4",
    "欧盟卡航包税直送CDG7仓EU-TD5",
    "欧盟卡航包税超大件EU-TL",
    "欧盟卡航包税DHL派送EU-T1",
    "欧盟卡航包税UPS派送EU-TX",
    "欧盟海运包税直送FBA仓EU-WD4",
    "欧盟海运包税直送CDG7仓EU-WD5",
    "欧盟海运包税卡派EU-WK",
    "欧盟海运包税UPS派送EU-W",
    "欧盟海运包税直送DTM2仓EU-WD1",
    "欧盟海运包税直送HAJ1仓EU-WD2",
    "欧盟海运包税直送WRO5仓EU-WD3",
    "欧盟海运包税DHL派送EU-W1",
    "欧盟海运包税超大件EU-L1",
    "欧盟空运包税超大件EU-AL",
    "英国空运包税超大件UK-PL",
    "英国空运自税超大件UK-HL",
    "欧盟空派纯电自税UPS派送EU-NQ3",
    "欧盟海运自税MRW派送EU-NW2",
    "欧盟海运包税MRW派送EU-W2",
    "欧盟空派特快内电自税UPS派送EU-NCK1",
    "欧盟空派特快内电包税UPS派送CK1",
    "英国空派特快内电自税DPD派送CS1",
    "英国空派特快内电包税DPD派送CS2",
    "欧盟空派普线普货包税UPS派送S0",
    "欧盟空派普线内电包税UPS派送S1",
    "欧盟海运包税DS派送EU-W3",
    "英国空派普线普货自税DPD派送Y01",
    "英国空派普线普货包税DPD派送Y02",
    "英国空派普线内电自税DPD派送Y1",
    "英国空派普线内电包税DPD派送Y2",
    "英国卡航自税卡派UK-TK2",
    "英国卡航包税卡派UK-TK1",
    "英国卡航包税限时达DPD/FEDEX派送UK-TX1",
    "英国卡航自税限时达DPD/FEDEX派送UK-TX2",
    "英国卡航包税超大件UK-TL1",
    "英国卡航自税超大件UK-TL",
    "英国卡航包税DPD/FEDEX派送UK-T1",
    "英国卡航自税DPD/FEDEX派送UK-T2",
    "欧盟海运自税直送FBA仓EU-NWD4",
    "欧盟海运自税直送CDG7仓EU-NWD5",
    "英国铁路自税卡派UK-RT2",
    "英国铁路包税卡派UK-RT1",
    "英国铁路自税DPD/FEDEX派送UK-R2",
    "英国铁路包税DPD/FEDEX派送UK-R1",
    "英国铁路包税DPD/FEDEX派送UK-RK1",
    "英国铁路自税DPD/FEDEX派送UK-RK2",
    "英国铁路包税超大件UK-RL1",
    "英国铁路自税超大件UK-RL",
    "欧盟铁路包税卡派EU-RK",
    "欧盟铁路包税UPS派送EU-R",
    "欧盟铁路包税直送DTM2仓EU-RD1",
    "欧盟铁路包税超大件EU-RL",
    "欧盟铁路包税直送HAJ1仓EU-RD2",
    "欧盟铁路包税直送WRO5仓EU-RD3",
    "欧盟铁路包税直送FBA仓EU-RD4",
    "欧盟铁路包税直送CDG7仓EU-RD5",
    "欧盟铁路包税DHL派送EU-R1",
    "欧盟铁路包税UPS派送EU-RX",
    "欧盟海运自税UPS派送EU-NWH",
    "欧盟海运自税直送FBA仓EU-NWH1",
    "欧盟海运自税直送FBA仓EU-NWH2",
    "欧盟海运自税直送FBA仓EU-NWH3",
    "欧盟海运自税直送FBA仓EU-NWH4",
    "欧盟海运自税直送FBA仓EU-NWH5",
    "欧盟海运自税直送FBA仓EU-NWH6",
    "欧盟铁路包税直送ZAZ1仓EU-RD7",
    "欧盟卡航包税直送ZAZ1仓EU-TD7",
    "欧盟海运自税直送ZAZ1仓EU-ND7",
    "欧盟海运包税直送ZAZ1仓EU-WD7",
    "欧盟海运包税直送XOR1仓EU-WD6",
    "欧盟铁路包税直送XOR1仓EU-RD6",
    "欧盟卡航包税直送XOR1仓EU-TD6",
    "欧盟海运自税直送XOR1仓EU-NWD6",
    "英国普货空派递延",
    "英国普货空派包税",
)


def extract_logistics_channel(value: object) -> Optional[str]:
    """影刀 meibang.extract_logistics_channel:N3 原文和白名单条目都去掉**半角**空格后做子串包含,返回标准全名。

    ★ 影刀按列表顺序先命中先返回,四组「短名排在长名前」会吞掉 EU-NTX / EU-NWH / EU-TX / EU-RX;
      规格要求门户改最长匹配,这里在所有命中里取最长的(等长取靠前的),是有意的偏离。
    ★ 只去半角空格,全角空格 / 换行 / 制表符照影刀不处理,识别不到就是「获取失败！」。
    """
    if value is None:
        return None
    text = str(value).replace(" ", "")
    hits = [channel for channel in LOGISTICS_CHANNELS if channel.replace(" ", "") in text]
    return max(hits, key=len) if hits else None


def fill(ctx: InvoiceContext, ws: Worksheet, sink: ImageSink) -> FillStats:
    stats = FillStats()

    
    write(ws, "B1", ctx.fba_code)
    channel = extract_logistics_channel(ctx.channel_raw)
    write(ws, "B2", channel if channel is not None else CHANNEL_FAILED)
    if ctx.warehouse_code and ctx.warehouse_row:
        row = list(ctx.warehouse_row)
        for offset, index in enumerate(_ADDRESS_INDEXES):
            if index is None:
                value = ""                      
            else:
                value = row[index] if index < len(row) else None
            write(ws, f"B{3 + offset}", value)
    else:
        
        
        write(ws, "B3", ADDRESS_FAILED)
    if ctx.vat_row:
        if len(ctx.vat_row) > 1:
            write(ws, "F10", ctx.vat_row[1])
        if len(ctx.vat_row) > 2:
            write(ws, "F11", ctx.vat_row[2])

    
    row = DATA_START_ROW
    for serial, box, lines in box_lines(ctx.plan):
        box_start = row
        for sku, _msku, qty in lines:
            customs = ctx.customs.get(sku)
            write(ws, f"A{row}", box_id(ctx.fba_code, serial))
            if customs is None:
                write(ws, f"B{row}", missing_hs_text(sku))
                write(ws, f"I{row}", qty)
                stats.missing_hs += 1
            else:
                write_row(
                    ws,
                    row,
                    "B",
                    [
                        customs.name_en,
                        customs.name_cn,
                        customs.hs_code,
                        customs.material,
                        "for home use",
                        "无",
                        "无",
                        qty,
                        customs.unit_price,
                    ],
                )
                write(ws, f"O{row}", customs.sale_url)
            row += 1
            stats.rows += 1
        
        write_row(ws, box_start, "K", [box.weight_kg, box.length_cm, box.width_cm, box.height_cm])
        stats.boxes += 1

    write(ws, "B15", stats.boxes)
    return stats


def filename(ctx: InvoiceContext, stats: FillStats) -> str:
    """`{店铺}-{fba_code}-{N3 原文}-不带电-{N}箱-{MM.DD}.xlsx` —— 用 N3 原值,不是 B2 那个标准渠道名。"""
    return f"{ctx.shop_name}-{ctx.fba_code}-{ctx.channel_raw}-不带电-{stats.boxes}箱-{ctx.today:%m.%d}.xlsx"


MEIBANG = VendorTemplate(
    key="meibang",
    display="美邦",
    template_file="美邦发票模板.xlsx",
    fill=fill,
    filename=filename,
    has_images=False,
)
