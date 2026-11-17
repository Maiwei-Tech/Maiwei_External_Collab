"""Procurement-controlled deadlines, versioned into the extension attachment."""
import copy
import hashlib
import io
import uuid
from datetime import date
import openpyxl
from sqlalchemy import select
from procurement_clearance import records, workflow, disposal, storage, service
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review


def validate_date(value):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        workflow.fail("延长截止日期格式应为YYYY-MM-DD", 422)
    if parsed < date.today():
        workflow.fail("延长截止日期不能早于今天", 422)
    return value


def candidates(reviews):
    return [(r.file_key + ":" + row["rowId"], row) for r in reviews for values in r.payload["sheets"].values()
            for row in values if not service.is_disposal_plan(row.get("运营方案")) and not str(row.get('运营方案') or '').startswith('异常｜原因：')]


def from_shipping_plans(reviews):
    """No batch default: only explicit shipping months have a deadline."""
    from procurement_clearance.plan_options import parse
    from procurement_clearance.retention import forecast
    overrides, fees = {}, {}
    for identity, row in candidates(reviews):
        choice = parse(row.get('运营方案', ''), strict=False)
        if choice['kind'] != 'ship':
            continue
        overrides[identity] = choice['deadline']
        fees[identity] = forecast(row['120天以上库存'], row.get('isChild', False), choice)
    return {'mode': 'shipping_month_only_v1', 'defaultDate': '', 'overrides': overrides, 'fees': fees}


def add_sheet(book, reviews, period):
    if not period:
        return
    sheet = book.create_sheet("延长期限")
    sheet.append(["明细编号", "SKU", "品名", "仓库", "运营方案", "延长截止日期", "计费数量（超120天）", "类型", "月费率（元）", "计费开始日期", "折算月数", "预测仓储费（元）", "计费说明"])
    from procurement_clearance.retention import forecast
    for identity, row in candidates(reviews):
        if period.get("mode") == "shipping_month_only_v1" and identity not in period.get("overrides", {}):
            continue
        deadline = period.get("overrides", {}).get(identity) or period.get("defaultDate")
        fee = period.get("fees", {}).get(identity) or forecast(row["120天以上库存"], row.get("isChild", False), {"text": row.get("运营方案", ""), "deadline": deadline})
        sheet.append([identity, row["SKU"], row["品名"], row.get("仓库", ""), row.get("运营方案", ""),
                      deadline, float(row["120天以上库存"]), "子体" if row.get("isChild") else "成品", float(fee["rate"]),
                      fee["startDate"], fee["months"], float(fee["amount"]) if fee["amount"] is not None else None, fee["basis"]])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str): cell.data_type = "s"


def save(uid, rid, default_date, overrides, expected_generation):
    validate_date(default_date)
    for value in overrides.values(): validate_date(value)
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == rid, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if not run: workflow.fail("记录不存在或不属于当前账号", 404)
        if run.summary.get("journeyStep") != 4:
            workflow.fail("请在第四步设置审批延长期限")
        old = run.summary.get("disposal")
        if not old or old["id"] != expected_generation:
            workflow.fail("文件版本已变化，请刷新")
        approvals = run.summary.get("approvals", {})
        if approvals.get("extension", {}).get("instanceCode") or any(
                s.get("status") in {"uploading", "sending", "unknown"} for s in approvals.values()):
            workflow.fail("延长审批已发起或存在提交待核状态，期限不可修改")
        reviews = db.query(Review).filter_by(conversion_id=rid).all()
        targets = candidates(reviews)
        if not targets or set(overrides) - {key for key, _ in targets}:
            workflow.fail("延长期限包含无效明细", 422)
        from procurement_clearance.plan_options import parse
        overrides = dict(overrides)
        for identity, row in targets:
            choice = parse(row.get('运营方案', ''), row.get('extensionDeadline', ''))
            if choice['kind'] == 'ship':
                validate_date(choice['deadline'])
                overrides[identity] = choice['deadline']
        period = {"defaultDate": default_date, "overrides": overrides, "savedAt": records.now().isoformat(), "userId": uid}
        from procurement_clearance import retention
        changed = []
        for review in reviews:
            payload = copy.deepcopy(review.payload)
            for values in payload["sheets"].values():
                for row in values:
                    if not service.is_disposal_plan(row.get("运营方案")) and not str(row.get('运营方案') or '').startswith('异常｜原因：'):
                        row["extensionDeadline"] = overrides.get(review.file_key + ":" + row["rowId"]) or default_date
                        if row.get("ledgerId"): changed.append(row)
            review.payload = payload
        retention.publish_batch_changes(db, {"changed": changed}, uid)
        period["fees"] = {identity: retention.forecast(row["120天以上库存"], row.get("isChild", False),
            {"text": row.get("运营方案", ""), "deadline": overrides.get(identity) or default_date}) for identity, row in targets}
        
        for review in reviews: review.payload = copy.deepcopy(review.payload)
        previous = storage.directory(uid, rid) / "disposal" / old["id"]
        generation = str(uuid.uuid4())
        folder = previous.parent / generation
        folder.mkdir()
        meta = copy.deepcopy(old)
        try:
            for file in meta["files"]:
                content = (previous / (file["key"] + ".xlsx")).read_bytes()
                if hashlib.sha256(content).hexdigest() != file["sha256"]:
                    workflow.fail("原文件校验失败")
                if file["key"] == "other":
                    book = openpyxl.load_workbook(io.BytesIO(content))
                    if "延长期限" in book.sheetnames: del book["延长期限"]
                    add_sheet(book, reviews, period)
                    content = disposal.encode(book)
                (folder / (file["key"] + ".xlsx")).write_bytes(content)
                file["sha256"] = hashlib.sha256(content).hexdigest()
            meta.update(id=generation, generatedAt=records.now().isoformat())
            run.summary = {**run.summary, "extensionPeriod": period, "disposal": meta,
                           "disposalHistory": [*run.summary.get("disposalHistory", []), old]}
            db.commit()
        except Exception:
            import shutil
            shutil.rmtree(folder)
            raise
        return records.public(run)


def ensure_ready(summary):
    """Compatibility hook: no global deadline is required for extension approval."""
    period = summary.get("extensionPeriod") or {}
    if period.get('mode') == 'shipping_month_only_v1':
        for value in period.get("overrides", {}).values(): validate_date(value)
