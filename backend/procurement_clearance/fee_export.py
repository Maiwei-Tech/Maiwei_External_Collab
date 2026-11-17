"""Download a read-only warehouse fee snapshot, without additional ERP requests."""
import io
from decimal import Decimal
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from fastapi import HTTPException
from procurement_clearance import retention, records, service
from procurement_clearance.plan_options import file_text


STATUS = {"approved": "已审批", "pending": "审批中", "draft": "待审批"}


def append(sheet, values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str): cell.data_type = "s"


def amount(value):
    return float(Decimal(str(value))) if value is not None else None


def decorate(sheet, headers, widths, money=()):
    append(sheet, headers)
    sheet.freeze_panes = "C6"
    sheet.row_dimensions[5].height = 34
    for cell in sheet[5]:
        cell.fill = PatternFill("solid", fgColor="E8EEF8")
        cell.font = Font(name="宋体", size=11, bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for i, width in enumerate(widths, 1): sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.sheet_view.showGridLines = False
    sheet._fee_money_columns = money


def finish(sheet):
    sheet.auto_filter.ref = f"A5:{get_column_letter(sheet.max_column)}{max(5, sheet.max_row)}"
    for row in sheet.iter_rows(min_row=6):
        for cell in row:
            cell.font = Font(name="宋体", size=11)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if cell.column in sheet._fee_money_columns: cell.number_format = '#,##0.00'


def sheet(book, name, title, context):
    page = book.create_sheet(name)
    append(page, [title])
    page["A1"].font = Font(name="宋体", size=16, bold=True)
    append(page, [context])
    append(page, ["按当前剩余良品从库龄第121天回算，含截止日；不足月按自然月天数折算。成品0.30元/个/月，子体0.10元/个/月。"])
    append(page, ["来源：领星库存及批次快照；不是每日历史库存账单。空白费用表示待计算/确认；累计费按SKU汇总后取分，批次显示金额相加可能有分币差异。"])
    for row in (2, 3, 4):
        page.merge_cells(start_row=row, start_column=1, end_row=row, end_column=8)
        page.cell(row, 1).alignment = Alignment(wrap_text=True, vertical="top")
        page.row_dimensions[row].height = 32
    return page


def export(warehouse="", q="", unfilled=False, exceptions_only=False, filled=False, exceptions_all=False, work_state=''):
    if warehouse and warehouse not in service.WAREHOUSES: raise HTTPException(422, "请选择有效仓库")
    with records.SessionLocal() as db:
        items = retention.filtered_items(db, warehouse, q)
        if work_state:
            from procurement_clearance.daily_products import work_context
            items = [r for r in items if work_context(r)['workState'] == work_state]
        from procurement_clearance.plan_options import is_exception, is_open_exception
        if exceptions_only: items = [item for item in items if (is_exception(item.plan.get('text')) if exceptions_all else is_open_exception(item.plan.get('text'), item.plan.get('exception')))]
        if filled: items = [item for item in items if item.plan.get('text', '').strip()]
        rows = [retention.output(item) for item in items if not unfilled or not item.plan.get("text", "").strip()]
        sync = db.get(retention.Sync, 1)
        sync_payload = dict(sync.payload) if sync else {}
    rows = retention.display_rows(rows)
    context = f"导出时间：{records.now().isoformat()}；库存快照：{sync_payload.get('queriedAt', '尚未取数')}；仓库：{warehouse or '全部仓库'}；SKU筛选：{q or '全部'}；仅未填写：{'是' if unfilled else '否'}"
    context += f"；仅异常方案：{'是' if exceptions_only else '否'}；包含已处理异常：{'是' if exceptions_all else '否'}"
    context += f"；仅已填写：{'是' if filled else '否'}"
    book = Workbook()
    book.remove(book.active)
    summary = sheet(book, "费用汇总", "仓库费用清单（人民币元）", context)
    decorate(summary, ["仓库", "商品数", "超120天数量", "每月仓储费", "已核对累计费", "累计费待核对商品数", "已确认延长预算", "延长预算待确认商品数"], [24,14,18,20,22,24,22,26], (4,5,7))
    batches = []
    for wh in ([warehouse] if warehouse else service.WAREHOUSES):
        data = [row for row in rows if row["warehouse"] == wh]
        known = [row for row in data if row.get("batchCosts", {}).get("status") == "calculated" and row["batchCosts"].get("amount") is not None]
        budgets = [row for row in data if row["fee"].get("amount") is not None]
        totals = [wh, len(data), sum(row["aged120"] for row in data),
                  float(sum((Decimal(row["fee"]["monthlyAmount"]) for row in data), Decimal("0"))),
                  float(sum((Decimal(row["batchCosts"]["amount"]) for row in known), Decimal("0"))), len(data)-len(known),
                  float(sum((Decimal(row["fee"]["amount"]) for row in budgets), Decimal("0"))), len(data)-len(budgets)]
        append(summary, totals)
        detail = sheet(book, wh, f"{wh} · 商品费用明细", context)
        decorate(detail, ["仓库", "SKU", "品名", "类型", "超120天数量", "月单价（元/个）", "每月仓储费", "超120天累计费", "累计费状态", "计费截止日", "运营方案", "延长截止日期", "延长预算", "方案状态", "批次取数时间", "待核对说明", "组别", "创建人（负责人）"], [24,26,44,12,18,20,20,22,22,18,44,20,20,18,34,48,20,20], (6,7,8,13))
        for row in data:
            cost = row.get("batchCosts", {})
            verified = cost.get("status") == "calculated" and cost.get("amount") is not None
            append(detail, [wh,row["sku"],row.get("name", ""),"子体" if row["isChild"] else "成品",row["aged120"],amount(row["fee"]["rate"]),amount(row["fee"]["monthlyAmount"]),amount(cost.get("amount")) if verified else None,"已核对" if verified else "待读取/核对",cost.get("asOf", ""),file_text(row["plan"].get("text", "")),row["plan"].get("deadline", ""),amount(row["fee"].get("amount")),STATUS.get(row["plan"].get("status"),"未填写"),cost.get("queriedAt", ""),"；".join(cost.get("notes", [])),row.get("group") or "组别待核对",row.get("displayCreator") or "负责人待核对"])
            for batch in cost.get("batches", []):
                batches.append([wh,row["sku"],batch["batchNo"],batch.get("inboundAt", ""),batch["quantity"],batch.get("ageDays"),batch.get("chargeStart", ""),batch.get("chargeDays"),amount(row["fee"]["rate"]),amount(batch.get("amount")),cost.get("asOf", ""),"；".join(f"{s['month']}：{s['days']}/{s['daysInMonth']}" for s in batch.get("segments", []))])
        finish(detail)
        append(detail, ["合计", "", "", "", totals[2], None, totals[3], totals[4], f"待核对{totals[5]}条", "", "", "", totals[6], f"预算待确认{totals[7]}条"])
        for cell in detail[detail.max_row]:
            cell.fill = PatternFill("solid", fgColor="FFF2CC")
            cell.font = Font(name="宋体", size=11, bold=True)
            if cell.column in (7,8,13): cell.number_format = '#,##0.00'
    finish(summary)
    values = ["合计"] + [float(sum((Decimal(str(summary.cell(row, col).value)) for row in range(6, summary.max_row+1)), Decimal("0"))) for col in range(2,9)]
    append(summary, values)
    for cell in summary[summary.max_row]:
        cell.fill = PatternFill("solid", fgColor="FFF2CC")
        cell.font = Font(name="宋体", size=11, bold=True)
        if cell.column in (4,5,7): cell.number_format = '#,##0.00'
    evidence = sheet(book, "入库批次计费依据", "入库批次计费依据", context)
    decorate(evidence, ["仓库","SKU","入库批次","批次入库时间（最后一次）","剩余良品","在仓天数","计费起始日","收费天数","月单价（元/个）","批次累计费","计费截止日","自然月折算（收费天数/月天数）"], [24,26,24,30,16,16,20,16,22,22,20,65], (9,10))
    for batch in batches: append(evidence, batch)
    finish(evidence)
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()
