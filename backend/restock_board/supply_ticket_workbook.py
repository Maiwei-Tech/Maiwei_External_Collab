"""Render the repository's warehouse template from a frozen portal ticket."""
from copy import copy
from io import BytesIO
from pathlib import Path
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter
from new_product_shipping.workbook import text_cell, copy_style


def render(ticket, code, plan_date, operator):
    source = load_workbook(Path(__file__).parents[1] / "new_product_shipping" / "template.xlsx").active
    book = Workbook()
    sheet = book.active
    sheet.title = "发货计划"
    sheet.sheet_format = copy(source.sheet_format)
    sheet.page_margins = copy(source.page_margins)
    
    merged = {}
    for row in ticket["lines"]:
        key = (row["sku"], row["msku"], row["fnsku"])
        if key not in merged:
            merged[key] = dict(row, qty=0)
        merged[key]["qty"] += row["qty"]
    rows = list(merged.values())
    shift = len(rows) - 7
    for col in range(1, 18):
        letter = get_column_letter(col)
        sheet.column_dimensions[letter] = copy(source.column_dimensions[letter])
    for line in range(1, 26):
        if 6 <= line <= 12:
            continue
        target = line + shift if line >= 13 else line
        sheet.row_dimensions[target] = copy(source.row_dimensions[line])
        for col in range(1, 18):
            src, dst = source.cell(line, col), sheet.cell(target, col)
            copy_style(src, dst)
            if src.data_type == "f":
                dst.value = Translator(src.value, origin=src.coordinate).translate_formula(dst.coordinate)
            elif isinstance(src.value, str):
                text_cell(dst, src.value)
            else:
                dst.value = src.value
    for area in source.merged_cells.ranges:
        if 6 <= area.min_row <= 12 or area.max_col > 17:
            continue
        offset = shift if area.min_row >= 13 else 0
        sheet.merge_cells(start_row=area.min_row+offset, end_row=area.max_row+offset,
                          start_column=area.min_col, end_column=area.max_col)
    for index, row in enumerate(rows, 6):
        sheet.row_dimensions[index].height = source.row_dimensions[6].height
        for col in range(1, 18):
            copy_style(source.cell(6, col), sheet.cell(index, col))
        sheet.merge_cells(start_row=index, end_row=index, start_column=2, end_column=4)
        for col, field in ((1, "sku"), (2, "name"), (6, "msku"), (7, "fnsku")):
            text_cell(sheet.cell(index, col), row[field])
        sheet.cell(index, 5, row["qty"])
        text_cell(sheet.cell(index, 8), "普通")
        sheet.cell(index, 17, f"=SUM(J{index}:P{index})")
    for cell, value in (("A1", "迈为科技发货计划表"), ("B3", operator), ("A3", ticket["store"]),
                        (f"A{13+shift}", "备注："),
                        ("N3", {"AIR":"空运", "TRUCK":"卡航", "SEA":"海运"}[ticket["lane"]])):
        text_cell(sheet[cell], value)
    sheet["A1"].comment = Comment("门户凑票草稿，生成表格不锁库存；正式提交前核对实物、件数及已有计划。", "发货计划")
    sheet["G2"] = "发货日期"
    sheet["G3"] = plan_date
    sheet["G3"].number_format = 'm"月"d"日"'
    sheet.freeze_panes = "A6"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup = copy(source.page_setup)
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_area = f"A1:Q{25+shift}"
    audit = book.create_sheet("凑票依据")
    audit.append(["门户票号", "规则版本", "任务", "SKU", "英文品名", "单件凑票重量(g)", "来源渠道", "本票数量", "出货仓", "品名来源", "重量来源", "自动品名", "自动重量(g)", "建议日期", "备货批次ID", "备货批次", "本批优先级", "本批备注", "安排版本"])
    for row in ticket["lines"]:
        evidence = row.get("materialEvidence") or {}
        batch, arrangement = ticket.get("batch") or {}, row.get("arrangement") or {}
        audit.append([code, ticket["ruleVersion"], row["taskId"], row["sku"], row["englishName"], row["weightG"], row["sourceLane"], row["qty"], row["warehouse"], evidence.get("usedNameSource"), evidence.get("usedWeightSource"), evidence.get("englishName"), evidence.get("weightG"), evidence.get("snapshotDate"), batch.get("id"), batch.get("name"), arrangement.get("priority"), arrangement.get("note"), arrangement.get("version")])
        for cell in audit[audit.max_row]:
            if isinstance(cell.value, str):
                text_cell(cell, cell.value)
    audit.freeze_panes = "A2"
    for col in range(1, 20):
        audit.column_dimensions[get_column_letter(col)].width = 24
    output = BytesIO()
    book.save(output)
    return output.getvalue()
