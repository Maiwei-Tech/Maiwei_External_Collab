"""Render the supplied operator/warehouse template without example identities."""
from copy import copy
from io import BytesIO
from pathlib import Path
import re

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter


def text_cell(cell, value):
    cell.value = str(value or "")
    cell.data_type = "s"  


def copy_style(source, destination):
    
    for name in ("font", "fill", "border", "alignment", "protection"):
        setattr(destination, name, copy(getattr(source, name)))
    destination.number_format = source.number_format


def download_filename(tickets, channel, plan_date, *, preview_only=False):
    def safe(value):
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', str(value))
        return re.sub(r'\s+', ' ', cleaned).strip(' .-')[:80].rstrip(' .-') or '未命名'

    shops = sorted({ticket["shop"] for ticket in tickets})
    shop = shops[0] if len(shops) == 1 else f"{shops[0]}等{len(shops)}店"
    channels = sorted({ticket.get("channel") or channel for ticket in tickets})
    channel_name = channels[0] if len(channels) == 1 else f"{channels[0]}等{len(channels)}渠道"
    assembly = any(item.get("requires_assembly") for ticket in tickets for item in ticket["items"])
    return f"新品到货发货计划-{safe(shop)}-{safe(channel_name)}-{plan_date}{'-库存待核草稿' if preview_only else ''}{'-待组装草稿' if assembly else ''}.xlsx"


def build_check_workbook(items, snapshot):
    """Export every checked row, including blocked ones; this is not a shipping plan."""
    template = load_workbook(Path(__file__).with_name("template.xlsx")).active
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "发货库存核对"
    headers = ["店铺", "运营", "SKU", "品名", "出货仓", "仓库ID", "仓库可用", "签收未入库",
               "签收待核采购量", "采购未入库量", "待处理计划占用", "新计划余额", "本仓新计划上限",
               "核对状态", "近期计划与状态", "未入库采购单", "已核实签收采购单", "签收待核采购单",
               "签收运单与日期", "已入库采购单", "源同步时间"]
    sheet.append(["发货库存核对表"])
    sheet.append(["只读核对，不是新发货计划；待核采购不计可发量。余额已扣待处理计划，同SKU跨仓余额不要相加。"])
    sheet.append([f"查询时间：{snapshot}"])
    sheet.append(headers)
    for row in items:
        signed, unverified = row.get("signed_available"), row.get("signed_pending_verification_quantity")
        if unverified is None or unverified > 0:
            signed = f"已核实{signed}；另有待核" if signed else "待核"
        plans = "；".join(f"{plan.get('serial_number') or '单号待核'} · {plan.get('status') or '状态待核'}"
                         f" · 计划{plan['plan_quantity'] if plan.get('plan_quantity') is not None else '待核'}"
                         for plan in row.get("shipping_plans", []))
        values = [row.get("shop", ""), row.get("operator", ""), row.get("sku", ""), row.get("product_name", ""),
                  row.get("warehouse", ""), row.get("wid", ""), row.get("available"), signed, unverified,
                  row.get("purchase_unentered_quantity"), row.get("pending_reserved"), row.get("remaining"),
                  row.get("max_quantity"), row.get("status", ""), plans or "无近期计划",
                  "、".join(row.get("purchase_unentered_orders", [])), "、".join(row.get("signed_orders", [])),
                  "、".join(row.get("signed_pending_verification_orders", [])),
                  "；".join(f"{evidence.get('tracking') or '运单待核'} · {evidence.get('signed_at') or '日期待核'}"
                           for evidence in row.get("signed_evidence", [])),
                  "、".join(row.get("entered_orders", [])), row.get("source_synced_at", "")]
        sheet.append(["待核" if value is None else value for value in values])
    for cells in sheet:
        for cell in cells:
            copy_style(template["A5" if cell.row in (1, 4) else "A6"], cell)
            if isinstance(cell.value, str):
                text_cell(cell, cell.value)
    for line in (1, 2, 3):
        sheet.merge_cells(start_row=line, end_row=line, start_column=1, end_column=len(headers))
    for col, title in enumerate(headers, 1):
        sheet.column_dimensions[get_column_letter(col)].width = 42 if title in ("品名", "近期计划与状态") else 24
    sheet.freeze_panes = "G5"
    sheet.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{sheet.max_row}"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_workbook(tickets, request, snapshot):
    preview_only = getattr(request, "preview_only", False)
    draft_note = "库存未满足，按手填数量生成；不占用库存，执行前核对实物和已有计划。"
    template = load_workbook(Path(__file__).with_name("template.xlsx")).active
    workbook = Workbook()
    summary = workbook.active
    summary_only = bool(tickets) and all(ticket.get("summary_only") for ticket in tickets)
    summary.title = "发货汇总" if summary_only else "拆票总览"
    summary.append(["方案票次", "店铺", "出货仓", "物流渠道", "品名数", "SKU数", "件数", "分票说明", "发货运营", "产品毛重估算(kg)", "缺少单件毛重SKU数", "货型", "产品体积重估算(kg)", "计费重估算(kg)", "起送核验"])
    if summary_only:
        summary.cell(1, 1, "发货计划")
        summary.cell(1, 8, "汇总说明")
        summary.cell(1, 15, "重量资料说明")
    detail = workbook.create_sheet("SKU明细与品名映射")
    restock = any(item.get("source") == "restock" for ticket in tickets for item in ticket["items"])
    assembly = any(item.get("requires_assembly") for ticket in tickets for item in ticket["items"])
    assembly_note = "含待组装组合品；先按加工计划配比组装，装箱前由仓库核实实物、件数及包装规格。草稿不锁库存。"
    detail.append(["方案票次", "合并品名", "店铺", "出货仓", "SKU", "中文名", "数量", "MSKU", "ASIN", "FNSKU", "采购单", "采购计划", "库存可用数", "可发上限", "查询时间", "源同步时间", "计划日期", "物流渠道", "Shipment ID", "实收数", "下架单号", "目的仓", "发货日期", "箱数", "到货日期", "库存表", "IEN", "产品开发人", "选品方式", "发货运营", "产品状态", "签收未入库估算数", "签收采购单", "签收运单", "质检状态", "单件毛重(g)", "本次产品毛重估算(kg)", "产品等级", "状态来源", "质检依据", "货型", "分类单件体积重(kg)", "分类单件毛重(kg)", "体积系数"])
    if summary_only:
        detail.cell(1, 1, "发货计划")
    if restock:
        for col, label in enumerate(("备货发货建议量", "建议日期", "待处理计划占用", "库存分配说明"), 45):
            detail.cell(1, col, label)
    else:
        detail.cell(1, 49, "线路匹配依据")
        for col, label in enumerate(("来源核对键", "同来源本次分配合计", "跨店公共来源占用", "跨店占用核验依据"), 45):
            detail.cell(1, col, label)
    if preview_only:
        summary.cell(1, 16, "草稿说明")
        detail.cell(1, 50, "草稿说明")
    if assembly:
        summary.cell(1, 17, "待组装套数")
        summary.cell(1, 18, "组装要求")
        for col, label in enumerate(("本次待组装套数", "已核子件可配套数", "加工计划及配比", "组装要求"), 51):
            detail.cell(1, col, label)
    for ticket in tickets:
        summary.append([ticket["ticket"], ticket["shop"], ticket["warehouse"], ticket["channel"],
                        ticket["group_count"], ticket["sku_count"], ticket["quantity"],
                        "所选商品合并汇总，运营判断" if ticket.get("summary_only") else
                        "允许放宽至11–12个品名" if ticket["group_count"] > 10 else "按品名分票",
                        ticket.get("operator") or request.operator,
                        ticket["weight_kg"], len(ticket["missing_weight_skus"]), ticket["cargo_type"],
                        ticket.get("volume_weight_kg"), ticket.get("estimated_chargeable_weight_kg"),
                        "；".join(note for note in (ticket.get("packaging_note"), ticket.get("dispatch_note") or
                            ("实重估算≥10kg" if ticket.get("minimum_weight_kg") and ticket.get("dispatch_ready") else "")) if note)])
        if preview_only:
            text_cell(summary.cell(summary.max_row, 16), draft_note)
        if assembly:
            count = sum(item.get("assembly_quantity", 0) for item in ticket["items"])
            summary.cell(summary.max_row, 17, count)
            if count:
                text_cell(summary.cell(summary.max_row, 18), assembly_note)
        sheet = workbook.create_sheet(ticket["ticket"])
        count = len(ticket["items"])
        shift = count - 7
        sheet.sheet_format = copy(template.sheet_format)
        sheet.page_margins = copy(template.page_margins)
        for col in range(1, 18):
            letter = get_column_letter(col)
            sheet.column_dimensions[letter] = copy(template.column_dimensions[letter])
        for row in range(1, 26):
            target_row = row + shift if row >= 13 else row
            if 6 <= row <= 12:
                continue
            sheet.row_dimensions[target_row] = copy(template.row_dimensions[row])
            for col in range(1, 18):
                src, dest = template.cell(row, col), sheet.cell(target_row, col)
                copy_style(src, dest)
                if src.value is not None:
                    if src.data_type == "f":
                        from openpyxl.formula.translate import Translator
                        dest.value = Translator(src.value, origin=src.coordinate).translate_formula(dest.coordinate)
                    elif isinstance(src.value, str):
                        text_cell(dest, src.value)
                    else:
                        dest.value = src.value
        for merge in template.merged_cells.ranges:
            if merge.max_col > 17 or 6 <= merge.min_row <= 12:
                continue
            offset = shift if merge.min_row >= 13 else 0
            sheet.merge_cells(start_row=merge.min_row+offset, end_row=merge.max_row+offset,
                              start_column=merge.min_col, end_column=merge.max_col)
        for index in range(count):
            row = index + 6
            sheet.row_dimensions[row].height = template.row_dimensions[6].height
            for col in range(1, 18):
                copy_style(template.cell(6, col), sheet.cell(row, col))
            sheet.merge_cells(start_row=row, end_row=row, start_column=2, end_column=4)
            if index < len(ticket["items"]):
                item = ticket["items"][index]
                for col, field in ((1,"sku"), (2,"product_name"), (6,"msku"), (7,"fnsku")):
                    text_cell(sheet.cell(row, col), item[field])
                sheet.cell(row, 5, item["quantity"])
                text_cell(sheet.cell(row, 8), str(item.get("product_type") or "").strip() or "普通")
                if item.get("requires_assembly"):
                    sheet.cell(row, 8).comment = Comment(
                        f"待组装 {item['assembly_quantity']} 套；已核子件可配 {item.get('assembly_available') if item.get('assembly_available') is not None else '待核'} 套。{assembly_note}", "发货计划直出")
                values = [ticket["ticket"], item["product_group"], item["shop"], item["warehouse"],
                          item["sku"], item["product_name"], item["quantity"], item["msku"], item["asin"], item["fnsku"],
                          ", ".join(item["purchase_orders"]), ", ".join(item["purchase_plans"]),
                          item["available"], item.get("max_quantity", item["remaining"]), snapshot, item["source_synced_at"],
                          request.plan_date, ticket["channel"]] + [None] * 9 + [
                              item.get("developer", ""), "自主发货" if item.get("planning_mode") == "manual" else
                              "备货建议" if item.get("source") == "restock" else "已签收待入库" if item.get("signed_queue") else
                              "手动SKU凑货" if item.get("manual") else "新品采购",
                              ticket.get("operator") or request.operator, item.get("product_status", "待核对"),
                              item.get("signed_available", 0), ", ".join(item.get("signed_orders", [])),
                              ", ".join(evidence.get("tracking", "") for evidence in item.get("signed_evidence", [])),
                              item.get("qc_evidence", {}).get("status", "待核对"), item.get("unit_weight_g"),
                              round(item["quantity"] * item["unit_weight_g"] / 1000, 3)
                              if item.get("unit_weight_g") is not None else None,
                              item.get("product_grade", ""), item.get("product_status_source", ""),
                              item.get("qc_evidence", {}).get("source", "未核对"), item["cargo_type"],
                              item.get("volume_weight_kg"),
                              item.get("qc_evidence", {}).get("weight_g") / 1000
                              if item.get("qc_evidence", {}).get("weight_g") is not None else None,
                              item.get("divisor")]
                if restock:
                    values.extend([item.get("suggested_quantity"), item.get("snapshot_date"),
                                   item.get("global_pending_reserved"), item.get("allocation_note")])
                else:
                    values.extend([item.get("key"), item.get("source_allocation_quantity", item["quantity"]),
                                   item.get("cross_shop_pending_reserved", 0), item.get("cross_shop_issue", ""),
                                   item.get("channel_source", "原填写线路")])
                detail.append(values)
                detail.cell(detail.max_row, 17).number_format = "yyyy-mm-dd"
                if assembly:
                    detail.cell(detail.max_row, 51, item.get("assembly_quantity", 0))
                    detail.cell(detail.max_row, 52, item.get("assembly_available", 0))
                    recipes = "；".join(f"{plan['plan_sn']} / {plan['ptp_sn']}：" + " + ".join(
                        f"{material['sku']}×{material['rate']}" for material in plan.get("materials", []))
                        for plan in item.get("assembly_evidence", []))
                    text_cell(detail.cell(detail.max_row, 53), recipes)
                    if item.get("requires_assembly"):
                        text_cell(detail.cell(detail.max_row, 54), assembly_note)
                if preview_only:
                    for col in (13, 14):
                        if detail.cell(detail.max_row, col).value is None:
                            text_cell(detail.cell(detail.max_row, col), "待核实")
                    if item.get("remaining") is None:
                        text_cell(detail.cell(detail.max_row, 14), "待核实")
                    text_cell(detail.cell(detail.max_row, 50), draft_note)
            sheet.cell(row, 17, f"=SUM(J{row}:P{row})")
        notes = []
        from .stock_transfer import notes as transfer_notes
        from .manual_stock import notes as manual_stock_notes
        if manual_stock_note := manual_stock_notes(ticket['items']):
            notes.append(manual_stock_note)
        transfer_note = transfer_notes(ticket['items'])
        if transfer_note:
            notes.append(transfer_note)
        if preview_only:
            notes.append(f"库存待核草稿：{draft_note}")
        if any(item.get("requires_assembly") for item in ticket["items"]):
            notes.append(f"含待组装：{assembly_note}")
        for address, value in {"A1":"迈为科技发货计划表", "A3":ticket["shop"],
                               "B3":ticket.get("operator") or request.operator, "E3":request.product_attribute,
                               "N3":ticket["channel"],
                               f"A{13+shift}":"备注："}.items():
            text_cell(sheet[address], value)
        if notes:
            sheet["A1"].comment = Comment("\n".join(notes), "发货计划直出")
        sheet["G3"] = request.plan_date
        sheet["G3"].number_format = 'm"月"d"日"'
        
        
        sheet.freeze_panes = template.freeze_panes
        sheet.print_area = f"A1:Q{25+shift}"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup = copy(template.page_setup)
        sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    for sheet in (summary, detail):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cells in sheet:
            for cell in cells:
                if isinstance(cell.value, str):
                    text_cell(cell, cell.value)
        for col in range(1, sheet.max_column+1):
            sheet.column_dimensions[get_column_letter(col)].width = 24 if col != 6 else 40
        for cell in sheet[1]:
            copy_style(template["A5"], cell)
    for ticket in reversed(tickets):
        sheet = workbook[ticket["ticket"]]
        workbook.move_sheet(sheet, offset=-workbook.index(sheet))
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
