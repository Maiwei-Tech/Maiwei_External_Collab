"""Optional supplier returns and immutable step-four export snapshots."""
import copy
import hashlib
import io
import uuid
import zipfile
from decimal import Decimal

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import select

from procurement_clearance import records, service, storage, workflow as w
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review


AMOUNT_FIELD = "总金额"
HEADERS = ["SKU", "品名", "组别", "创建人（负责人）", "可用量", "可用锁定量", "待到货量", "期望待到货量", "在仓库存", "在途库存", "总库存", "单价", "弃置金额", "运营方案"]
PLATFORMS = {"multi": ["希音", "多多"], "australia": ["澳洲"], "amazon": ["亚马逊"], "distribution": ["铺货"]}
NAMES = {**{k: v + "库存弃置.xlsx" for k, v in service.LABELS.items()}, "other": "非弃置库存处理.xlsx"}


def return_directory(uid, run_id):
    canonical = storage.directory(uid, run_id).name
    return storage.root() / "supplier-returns" / str(int(uid)) / canonical


def upload_return(uid, run_id, name, content):
    records.get(uid, run_id)
    if not storage.disk_ready():
        w.fail("文件数据盘未就绪，请联系管理员", 503)
    wb = service.workbook(content)
    cached = None
    try:
        count = 0
        cached = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        for sheet in wb:
            sheet.reset_dimensions()
            cached[sheet.title].reset_dimensions()
            for row, values in zip(sheet.iter_rows(), cached[sheet.title].iter_rows(values_only=True)):
                count += 1
                if count > service.MAX_ROWS:
                    w.fail("退供表最多支持150000行", 422)
                for cell, value in zip(row, values):
                    if cell.data_type == "f" and value is None:
                        w.fail("退供表含未计算的公式，请在Excel中计算保存或粘贴为值后上传", 422)
        if not count:
            w.fail("退供表不能为空", 422)
    finally:
        wb.close()
        if cached:
            cached.close()
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None:
            w.fail("记录不存在或不属于当前账号", 404)
        if run.status == "processing" or run.summary.get("journeyStep", 2) not in {1, 2, 3}:
            w.fail("请在第一至三步上传退供表")
        key = str(uuid.uuid4())
        path = return_directory(uid, run_id)
        path.mkdir(parents=True, exist_ok=True)
        target = path / (key + ".xlsx")
        meta = {"id": key, "name": name.replace("\\", "/").split("/")[-1][:255], "sha256": hashlib.sha256(content).hexdigest(), "uploadedAt": records.now().isoformat()}
        try:
            target.write_bytes(content)
            history = list(run.summary.get("returnUploads", [])) + [meta]
            run.summary = {**run.summary, "returnSupply": meta, "returnUploads": history}
            db.commit()
        except Exception:
            target.unlink(missing_ok=True)
            raise
    return records.get(uid, run_id)


def platform(key, sheet):
    if key == "multi":
        if sheet.startswith("希音"):
            return "希音"
        if sheet.startswith("多多"):
            return "多多"
        w.fail("多平台工作表缺少平台标识")
    return PLATFORMS[key][0]


def split_rows(reviews):
    discarded = {k: {p: [] for p in ps} for k, ps in PLATFORMS.items()}
    other = {p: [] for ps in PLATFORMS.values() for p in ps}
    for review in reviews:
        for sheet, rows in review.payload["sheets"].items():
            p = platform(review.file_key, sheet)
            for row in rows:
                if str(row.get('运营方案') or '').startswith('异常｜原因：'):
                    other.setdefault('异常待处理', []).append(row)
                    continue
                destination = discarded[review.file_key][p] if service.is_disposal_plan(row.get("运营方案")) else other[p]
                destination.append(row)
    return discarded, other


def decorate(sheet, headers, totals=False):
    yellow = PatternFill("solid", fgColor="FFFF00")
    border = Border(*( [Side(style="thin", color="000000")] * 4))
    for cells in sheet:
        for cell in cells:
            cell.font = Font(name="宋体", size=12, bold=cell.row == 1 or totals and cell.row == sheet.max_row)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = border
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if headers[cell.column - 1] in {"单价", "弃置金额"}:
                cell.number_format = "#,##0.00"
            if totals and cell.row == sheet.max_row or cell.row == 1 and headers[cell.column - 1] in {"总库存", "弃置金额", "运营方案"}:
                cell.fill = yellow
    for i, header in enumerate(headers, 1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 42 if header in {"品名", "运营方案"} else 18
    sheet.freeze_panes = "D2"
    sheet.auto_filter.ref = f"A1:{openpyxl.utils.get_column_letter(len(headers))}{max(1, sheet.max_row - (1 if totals else 0))}"
    sheet.row_dimensions[1].height = 32


def discard_workbook(sheets):
    from .plan_options import file_text
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        sheet = wb.create_sheet(name)
        sheet.append(HEADERS)
        for row in rows:
            sheet.append([service.display_creator(row) if h == "创建人（负责人）" else service.money(row.get(AMOUNT_FIELD)) if h == "弃置金额" else service.money(row.get(h)) if h == "单价" else file_text(row.get(h)) if h == "运营方案" else row.get(h) for h in HEADERS])
        totals = {"在途库存": "合计", "总库存": sum(Decimal(str(r["总库存"])) for r in rows),
                  "弃置金额": None if any(r.get(AMOUNT_FIELD) is None for r in rows) else service.money(sum((service.money(r[AMOUNT_FIELD]) for r in rows), Decimal(0)))}
        sheet.append([totals.get(h) for h in HEADERS])
        decorate(sheet, HEADERS, totals=True)
    return wb


def append_returns(target, content):
    
    source = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    try:
        for original in source:
            base = ("退供_" + original.title)[:31]
            name, counter = base, 1
            while name in target.sheetnames:
                counter += 1
                name = base[:27] + f"_{counter}"
            sheet = target.create_sheet(name)
            for row in original:
                for cell in row:
                    if cell.__class__.__name__ == "MergedCell":
                        continue
                    dest = sheet.cell(cell.row, cell.column, cell.value)
                    if isinstance(dest.value, str):
                        dest.data_type = "s"
                    dest.font = copy.copy(cell.font)
                    dest.fill = copy.copy(cell.fill)
                    dest.border = copy.copy(cell.border)
                    dest.number_format = cell.number_format
                    dest.protection = copy.copy(cell.protection)
                    dest.alignment = copy.copy(cell.alignment)
            for merged in original.merged_cells.ranges:
                sheet.merge_cells(str(merged))
            for key, value in original.column_dimensions.items():
                sheet.column_dimensions[key] = copy.copy(value)
            for key, value in original.row_dimensions.items():
                sheet.row_dimensions[key] = copy.copy(value)
            sheet.freeze_panes = original.freeze_panes
    finally:
        source.close()


def encode(wb):
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


def finalize(uid, run_id, without_return=False):
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None:
            w.fail("记录不存在或不属于当前账号", 404)
        if run.summary.get("journeyStep") == 4:
            return records.public(run)
        if run.status != "succeeded" or run.summary.get("journeyStep") != 3:
            w.fail("请先完成第三步")
        if AMOUNT_FIELD is None:
            w.fail("弃置金额计算口径待确认，暂不能生成第四步文件")
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid).order_by(Review.file_key).with_for_update()).scalars().all()
        if len(reviews) != 4:
            w.fail("四份结果文件不完整")
        for review in reviews:
            if review.status != "assigned" and any(review.payload.get("sheets", {}).values()):
                w.fail("请先完成第三步分配")
            if any(f["status"] == "open" for f in review.payload.get("assignmentFeedback", [])):
                w.fail("仍有分配反馈待处理")
        meta = run.summary.get("returnSupply")
        if not meta and not without_return:
            w.fail("尚未上传退供表，请确认无需退供表后继续")
        return_bytes = None
        if meta:
            path = return_directory(uid, run_id) / (str(uuid.UUID(meta["id"])) + ".xlsx")
            if not path.is_file():
                w.fail("退供文件缺失，请重新上传")
            return_bytes = path.read_bytes()
            if hashlib.sha256(return_bytes).hexdigest() != meta["sha256"]:
                w.fail("退供文件校验失败，请重新上传")
        discarded, other = split_rows(reviews)
        generated = {}
        for key, sheets in discarded.items():
            wb = discard_workbook(sheets)
            if key == "multi" and return_bytes:
                append_returns(wb, return_bytes)
            generated[key] = encode(wb)
        generated["other"] = service.export_workbook(other)
        from procurement_clearance.extension_period import from_shipping_plans, add_sheet
        period = from_shipping_plans(reviews)
        if period['overrides']:
            wb = openpyxl.load_workbook(io.BytesIO(generated["other"]))
            add_sheet(wb, reviews, period)
            generated["other"] = encode(wb)
        generation = str(uuid.uuid4())
        folder = storage.directory(uid, run_id) / "disposal" / generation
        folder.mkdir(parents=True)
        files = []
        try:
            for key, content in generated.items():
                (folder / (key + ".xlsx")).write_bytes(content)
                count = sum(map(len, discarded[key].values())) if key != "other" else sum(map(len, other.values()))
                files.append({"key": key, "name": NAMES[key], "rows": count, "sha256": hashlib.sha256(content).hexdigest()})
            for review in reviews:
                payload = copy.deepcopy(review.payload)
                w.audit(payload, uid, "生成第四步处置文件" + ("；确认不上传退供表" if not meta else "；已合并退供表"))
                review.status = "finalized"
                w.touch(review, payload)
            run.summary = {**run.summary, "extensionPeriod": period, "journeyStep": 4, "savedAt": records.now().isoformat(), "disposal": {
                "id": generation, "files": files, "generatedAt": records.now().isoformat(), "amountField": AMOUNT_FIELD,
                "withoutReturn": not bool(meta), "returnSupply": meta}}
            db.commit()
        except Exception:
            import shutil
            shutil.rmtree(folder)
            raise
        return records.public(run)


def attachment(uid, run_id, key):
    data = records.get(uid, run_id)
    meta = data["summary"].get("disposal")
    if data["step"] != 4 or not meta or key not in {*NAMES, "all"}:
        w.fail("处置文件不存在", 404)
    folder = storage.directory(uid, run_id) / "disposal" / str(uuid.UUID(meta["id"]))
    keys = list(NAMES) if key == "all" else [key]
    content = {}
    for item in keys:
        file = folder / (item + ".xlsx")
        expected = next(f["sha256"] for f in meta["files"] if f["key"] == item)
        if not file.is_file():
            w.fail("处置文件缺失，请联系管理员", 404)
        value = file.read_bytes()
        if hashlib.sha256(value).hexdigest() != expected:
            w.fail("处置文件校验失败")
        content[item] = value
    if key != "all":
        return content[key]
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for item, value in content.items():
            archive.writestr(NAMES[item], value)
    return stream.getvalue()


def return_to_plans(uid, run_id):
    """Reopen plans only before either approval has been created or is uncertain."""
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None:
            w.fail("记录不存在或不属于当前账号", 404)
        if run.summary.get("journeyStep") != 4:
            w.fail("请在第四步返回修改")
        approvals = run.summary.get("approvals", {})
        if any(s.get("instanceCode") or s.get("status") in {"uploading", "sending", "unknown"} for s in approvals.values()):
            w.fail("已有审批或提交结果待核实，不能返回修改")
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid).order_by(Review.file_key).with_for_update()).scalars().all()
        summary = copy.deepcopy(run.summary)
        previous = summary.pop("disposal", None)
        if previous:
            summary.setdefault("disposalHistory", []).append(previous)
        if approvals:
            summary.setdefault("approvalHistory", []).append(summary.pop("approvals"))
        for review in reviews:
            payload = copy.deepcopy(review.payload)
            review.status = "assigned"
            w.audit(payload, uid, "未发起审批，返回第三步修改方案；旧处置文件已归档，需重新生成")
            w.touch(review, payload)
        run.summary = {**summary, "journeyStep": 3, "savedAt": records.now().isoformat()}
        db.commit()
        return records.public(run)
