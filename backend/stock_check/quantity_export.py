"""纯库存数量 XLSX 导出：只格式化已查询的结果，不取数据库或上游数据。"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from stock_check.schemas import QuantityExportRequest


HEADERS = (
    "商品SKU", "产品名称", "类型", "所属组合SKU", "每套用量", "单位", "仓库", "SKU归属店铺",
    "现货+签收/齐货", "现货可用", "已签收/齐货待加工", "待到货/加工", "在途明细",
    "可用量归属", "待到货量归属",
    "锁定数量", "锁定及发货单明细",
)
_WIDTHS = (22, 40, 14, 22, 14, 10, 24, 30, 24, 14, 20, 16, 48, 48, 48, 16, 64)


def _cell(sheet, value):
    cell = WriteOnlyCell(sheet, value=value)
    if isinstance(value, str):
        
        cell.data_type = "s"
        cell.number_format = "@"
    elif value is not None:
        cell.number_format = "0.###############"
    cell.alignment = Alignment(vertical="top", wrap_text=True)
    return cell


def build_quantity_workbook(req: QuantityExportRequest) -> bytes:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("库存数量")
    sheet.freeze_panes = "A4"
    sheet.sheet_view.showGridLines = False
    headers = HEADERS + (("待采购计划量", "采购计划核对") if req.include_purchase_plans else ())
    widths = _WIDTHS + ((20, 48) if req.include_purchase_plans else ())
    last_column = get_column_letter(len(headers))
    sheet.auto_filter.ref = f"A3:{last_column}{len(req.rows) + 3}"
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    for number, (label, value) in enumerate((
        ("查询范围", req.query_scope), ("库存采集时间", req.queried_at),
    ), 1):
        cells = [_cell(sheet, label), _cell(sheet, value)]
        cells[0].font = Font(bold=True)
        sheet.row_dimensions[number].height = 30
        sheet.merged_cells.add(f"B{number}:{last_column}{number}")
        sheet.append(cells)
    header = [_cell(sheet, text) for text in headers]
    for cell in header:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24548A")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[3].height = 32
    sheet.append(header)
    for row in req.rows:
        quantities = (row.available_signed, row.available, row.signed_quantity, row.transit)
        unknown = "待核对" if row.quantity_review else "未查询"
        note = row.breakdown_note
        if not row.known:
            note = "\n".join(filter(None, (note, "本次查询范围无完整库存记录")))
        values = (
            row.sku, row.name, row.kind, row.parent_sku, row.per_set,
            "套" if row.kind == "组合品" else "件", row.warehouse, row.stores,
            *(value if value is not None else unknown for value in quantities),
            note,
            row.inventory_available_sources, row.inventory_transit_sources,
            row.locked if row.locked is not None else "未查询", row.stock_lock_note,
        )
        if req.include_purchase_plans:
            ready = row.purchase_plan_status == 'ready' and row.purchase_plan_quantity is not None
            state = '已核对' if ready else '待核对' if row.purchase_plan_status == 'review' else '未查询'
            values += (row.purchase_plan_quantity if ready else state, row.purchase_plan_note or state)
        sheet.append([_cell(sheet, value) for value in values])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_quantities(req: QuantityExportRequest) -> dict[str, str]:
    content = build_quantity_workbook(req)
    timestamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
    return {"file_name": f"库存查询数量_{timestamp}.xlsx",
            "file_b64": base64.b64encode(content).decode("ascii")}
