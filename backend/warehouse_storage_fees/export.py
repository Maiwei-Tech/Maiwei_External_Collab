from io import BytesIO

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


def export_workbook(report):
    if not report.get("result"):
        raise HTTPException(409, "报表尚未生成，无法导出")
    result = report["result"]
    book = Workbook()
    info = book.active
    info.title = "计费口径"
    for row in [("月份", report["month"][:7]), ("截至日末", result["through"]), ("取数开始", result["captured_start"]),
                ("取数结束", result["captured_end"]), ("计算版本", result["policy"]),
                ("计费公式", "每日超120天日末在库件数之和 × 月费率 ÷ 当月自然天数；按批次月金额四舍五入到分"),
                ("数量范围", "含待检、次品、锁定在库量；不含在途。第121天开始。当天尚未结束不计。"),
                ("审批口径", "缺少有效延期审批照常计费。审批状态为费用管理员人工核验，非飞书自动同步。"),
                ("已核算金额（元）", result["summary"]["amount"]), ("待核对批次", result["summary"]["pending_batches"]),
                ("注意", "金额不包含待核对批次；本文件仅包含当前用户可见且符合筛选条件的明细")]:
        info.append(row)
    detail = book.create_sheet("月度费用明细")
    detail.append(["仓库", "SKU", "品名", "批次号", "店铺", "FNSKU", "运营", "商品类型", "库龄起算日", "月费率", "超期件天", "超期自然日", "缺审批件天", "月费用（元）", "待核对原因"])
    daily = book.create_sheet("每日计费依据")
    daily.append(["仓库", "SKU", "批次号", "店铺", "FNSKU", "运营", "日期", "库龄", "日末在库量", "超期计费数量", "缺审批数量"])
    approvals = book.create_sheet("延期审批核验")
    approvals.append(["仓库", "SKU", "批次号", "审批实例", "开始日", "截止日", "批准数量", "核验状态", "飞书链接"])
    for r in result["rows"]:
        detail.append([r["warehouse"], r["sku"], r["product_name"], r["batch_no"], r["store_name"], r["fnsku"], r["owner_name"],
                       {"finished": "成品", "component": "子件"}.get(r["product_kind"], "待确认"), r["age_start"],
                       float(r["rate"]) if r["rate"] else None, r["quantity_days"], r["overdue_days"], r["unapproved_quantity_days"],
                       float(r["amount"]) if r["amount"] is not None else None, "；".join(r["issues"])])
        for d in r["days"]:
            daily.append([r["warehouse"], r["sku"], r["batch_no"], r["store_name"], r["fnsku"], r["owner_name"],
                          d["date"], d["age"], d["quantity"], d["chargeable_quantity"], d["unapproved_quantity"]])
        for a in r["approval_evidence"]:
            approvals.append([r["warehouse"], r["sku"], r["batch_no"], a["instance_code"], a["start"], a["end"], a["quantity"], a["status"], a["url"]])
    for sheet in book:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="365F91")
        for cells in sheet:
            for cell in cells:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 22
    info.column_dimensions["B"].width = 90
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()
