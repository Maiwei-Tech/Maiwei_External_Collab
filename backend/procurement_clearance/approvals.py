"""Owner preview, explicit submit and read-back of native Feishu approvals."""
import copy
import hashlib
import io
import json
import uuid
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

import openpyxl
from sqlalchemy import select

from auth.models import User
from procurement_clearance import approval_client as fs, disposal, records, service, workflow as w
from procurement_clearance.models import ClearanceConversion as Conversion

TITLES = {"disposal": "滞销弃置申请", "extension": "延长在仓时间申请"}
FIELDS = {
    "disposal": {"title": ("widget16510509704570001", "textarea"), "details": ("widget16510509950440001", "fieldList"), "attachment": ("widget16510510447300001", "attachmentV2")},
    "extension": {"date": ("widget17854833299720001", "date"), "group": ("widget17854832983740001", "input"), "reason": ("widget17854834534420001", "input"), "attachment": ("widget17854835041290001", "attachmentV2")}}
DETAILS = {"reason": ("widget17600630034480001", "input"), "quantity": ("widget16510510048490001", "input"), "date": ("widget16510510138590001", "date"), "amount": ("widget16510510254730001", "amount")}


def validate_kind(kind):
    if kind not in TITLES:
        w.fail("审批类型不存在", 404)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def validate_definition(kind, definition):
    if definition.get("status") != "ACTIVE":
        w.fail("飞书审批模板尚未启用")
    raw = definition.get("form")
    fields = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(fields, list):
        w.fail("审批字段定义无法读取")
    top = {f["id"]: f for f in fields}
    expected = {value[0]: value[1] for value in FIELDS[kind].values()}
    if any(top.get(key, {}).get("type") != kind for key, kind in expected.items()):
        w.fail("审批模板字段已变化，请重新确认字段映射")
    if any(f.get("required") and f["id"] not in expected for f in fields):
        w.fail("审批新增了必填字段，请更新门户映射")
    if kind == "disposal":
        children = top[FIELDS[kind]["details"][0]].get("children", [])
        children_by_id = {f["id"]: f for f in children}
        if len(children) != len(DETAILS) or any(children_by_id.get(key, {}).get("type") != typ for key, typ in DETAILS.values()):
            w.fail("审批费用明细字段已变化，请更新门户映射")
    return digest(fields)


def applicant(uid):
    from feishu.user_map import get_feishu_uid
    with records.SessionLocal() as db:
        person = db.get(User, uid)
        if not person or not person.is_active:
            w.fail("当前采购账号不可用", 403)
        name, username = person.full_name, person.username
    feishu_id = get_feishu_uid(username)
    if not feishu_id:
        w.fail("当前采购账号尚未匹配飞书用户，请核对账号映射")
    return {"id": feishu_id, "name": name}


def inputs(kind, values):
    output = {k: str(values.get(k) or "").strip() for k in ["title", "reason", "group", "date"]}
    needed = ["date", "title", "reason"] if kind == "disposal" else ["date", "reason", "group"]
    if any(not output[k] or len(output[k]) > 1000 for k in needed):
        w.fail("请补齐审批信息，每项不超过1000字", 422)
    try:
        date.fromisoformat(output["date"])
    except ValueError:
        w.fail("审批日期格式应为YYYY-MM-DD", 422)
    return output


def materials(uid, run_id, kind):
    run = records.get(uid, run_id)
    if run["step"] != 4 or not run["summary"].get("disposal"):
        w.fail("请先生成第四步处置文件")
    keys = list(disposal.PLATFORMS) if kind == "disposal" else ["other"]
    attachments, details, count = [], [], 0
    for key in keys:
        content = disposal.attachment(uid, run_id, key)
        attachments.append({"key": key, "name": disposal.NAMES[key], "sha256": hashlib.sha256(content).hexdigest()})
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            for sheet in book:
                if sheet.title.startswith("退供_") or sheet.title in {"延长期限", "异常待处理"}:
                    continue
                rows = list(sheet.iter_rows(values_only=True))
                data = rows[1:-1] if kind == "disposal" else rows[1:]
                count += len(data)
                if data:
                    headers = rows[0]
                    quantity = sum(Decimal(str(r[headers.index("总库存")])) for r in data)
                    amount = sum(Decimal(str(r[headers.index("弃置金额")])) for r in data) if kind == "disposal" else Decimal(0)
                    details.append({"platform": sheet.title, "rows": len(data), "quantity": str(quantity), "amount": str(service.money(amount))})
        finally:
            book.close()
    if not count:
        w.fail("当前类型没有库存明细，无需发起审批")
    return run, attachments, details, count


def preview(uid, run_id, kind, values):
    validate_kind(kind)
    values = inputs(kind, values)
    from procurement_clearance.pricing import ensure_ready
    ensure_ready(uid, run_id)
    run, attachments, details, count = materials(uid, run_id, kind)
    
    person = applicant(uid)
    try:
        definition = fs.definition(kind)
    except fs.ApprovalError as exc:
        w.fail(str(exc), 503)
    signature = validate_definition(kind, definition)
    result = {"kind": kind, "name": TITLES[kind], "applicantName": person["name"], "applicantId": person["id"],
        "inputs": values, "attachments": attachments, "details": details, "rows": count, "definitionHash": signature,
        "generation": run["summary"]["disposal"]["id"], "approvalCode": fs.APPROVAL_CODES[kind], "applicationId": fs.EXPECTED_APP_ID}
    result["fingerprint"] = digest(result)
    return result


def form_value(mapping, key, value):
    identifier, typ = mapping[key]
    return {"id": identifier, "type": typ, "value": value}


def build_form(plan, file_codes):
    kind, values = plan["kind"], plan["inputs"]
    mapping = FIELDS[kind]
    day = values["date"] + "T00:00:00+08:00"
    if kind == "disposal":
        details = [[form_value(DETAILS, "reason", values["reason"] + "（" + d["platform"] + "）"),
                    form_value(DETAILS, "quantity", d["quantity"]), form_value(DETAILS, "date", day),
                    form_value(DETAILS, "amount", d["amount"])] for d in plan["details"]]
        form = [form_value(mapping, "title", values["title"]), form_value(mapping, "details", details)]
    else:
        form = [form_value(mapping, "date", day), form_value(mapping, "group", values["group"]), form_value(mapping, "reason", values["reason"])]
    return form + [form_value(mapping, "attachment", file_codes)]


def write_state(uid, run_id, kind, attempt_id, updates):
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None:
            w.fail("批次不存在", 404)
        states = copy.deepcopy(run.summary.get("approvals", {}))
        state = states.get(kind, {})
        if state.get("id") != attempt_id:
            w.fail("审批请求已变化，请刷新核实")
        state.update(updates, updatedAt=records.now().isoformat())
        run.summary = {**run.summary, "approvals": states}
        if "remoteStatus" in updates:
            from procurement_clearance.retention import approval_result
            approval_result(db, run, kind, state)
            from procurement_clearance.approval_cycles import on_status
            on_status(db, run, kind, state)
        elif updates.get('status') == 'unknown':
            
            
            from procurement_clearance.approval_cycles import on_status
            on_status(db, run, kind, state)
        db.commit()
        return state


def submit(uid, run_id, kind, values, fingerprint):
    plan = preview(uid, run_id, kind, values)
    if plan["fingerprint"] != fingerprint:
        w.fail("审批表单、附件或发起人已变化，请重新预览")
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None or run.summary.get("disposal", {}).get("id") != plan["generation"]:
            w.fail("批次已变化，请重新预览")
        states = copy.deepcopy(run.summary.get("approvals", {}))
        previous = states.get(kind, {})
        if previous.get("instanceCode"):
            return previous
        if previous.get("status") in {"uploading", "sending", "unknown"}:
            w.fail("该申请正在提交或结果待核实，请勿重复发起")
        attempt_id = str(uuid.uuid4())
        history = list(previous.get("attempts", []))
        if previous:
            history.append({k: previous.get(k) for k in ["id", "status", "error", "createdAt", "fingerprint"]})
        from procurement_clearance.approval_cycles import freeze
        comparison = freeze(db, run, kind, plan['inputs'])
        states[kind] = {"id": attempt_id, "status": "uploading", "applicantName": plan["applicantName"],
            "comparison": comparison,
            "applicantId": plan["applicantId"], "applicationId": fs.EXPECTED_APP_ID, "approvalCode": plan["approvalCode"],
            "createdAt": records.now().isoformat(), "inputs": plan["inputs"], "fingerprint": fingerprint,
            "attachments": plan["attachments"], "details": plan["details"], "fileCodes": [], "attempts": history,
            "extensionPeriod": copy.deepcopy(run.summary.get("extensionPeriod")) if kind == "extension" else None}
        run.summary = {**run.summary, "approvals": states}
        db.commit()
    creating = False
    try:
        codes = []
        for file in plan["attachments"]:
            content = disposal.attachment(uid, run_id, file["key"])
            codes.append(fs.upload(file["name"], content))
            write_state(uid, run_id, kind, attempt_id, {"fileCodes": codes})
        write_state(uid, run_id, kind, attempt_id, {"status": "sending"})
        creating = True
        result = fs.create({"approval_code": plan["approvalCode"], "user_id": plan["applicantId"],
            "form": json.dumps(build_form(plan, codes), ensure_ascii=False), "uuid": attempt_id, "with_link": True})
        link = result.get("instance_link") or ""
        parsed = urlsplit(link)
        if parsed.scheme != "https" or not ((parsed.hostname or "").endswith(".feishu.cn") or parsed.hostname == "feishu.cn"):
            link = ""
        return write_state(uid, run_id, kind, attempt_id, {"status": "submitted", "remoteStatus": "PENDING", "instanceCode": result["instance_code"], "link": link, "error": ""})
    except Exception as exc:
        uncertain = creating and (not isinstance(exc, fs.ApprovalError) or exc.uncertain)
        message = str(exc) if isinstance(exc, fs.ApprovalError) else "审批结果未确认，请核实后处理"
        return write_state(uid, run_id, kind, attempt_id, {"status": "unknown" if uncertain else "failed", "error": message})


def task_names(tasks):
    ids = sorted({t["user_id"] for t in tasks if t.get("user_id")})
    if not ids: return {}
    try:
        from listing.db import get_db_engine
        from sqlalchemy import text, bindparam
        with get_db_engine().connect() as conn:
            query = text("SELECT `用户 ID` AS uid, `姓名` AS name FROM user_ids WHERE `用户 ID` IN :ids").bindparams(bindparam("ids", expanding=True))
            return {str(r["uid"]): str(r["name"]) for r in conn.execute(query, {"ids": ids}).mappings()}
    except Exception:
        return {}


def sync(uid, run_id, kind):
    validate_kind(kind)
    run = records.get(uid, run_id)
    state = run["summary"].get("approvals", {}).get(kind)
    if not state or not state.get("instanceCode"):
        w.fail("当前申请没有可读取的飞书审批编号")
    try:
        data = fs.instance(state["instanceCode"])
    except fs.ApprovalError as exc:
        w.fail(str(exc), 503)
    if data.get("approval_code") != state["approvalCode"] or data.get("user_id") != state["applicantId"]:
        w.fail("飞书审批定义或发起人与当前记录不一致，请核实")
    tasks = [{key: task.get(key, "") for key in ["id", "user_id", "node_id", "node_name", "status", "start_time", "end_time"]}
             for task in data.get("task_list", []) if isinstance(task, dict)]
    names = task_names(tasks)
    for task in tasks:
        task["userName"] = names.get(task["user_id"], "审批人员（姓名待核对）")
    from procurement_clearance.execution import milestone
    gate = milestone(data.get("status", "UNKNOWN"), tasks) if kind == "disposal" else None
    return write_state(uid, run_id, kind, state["id"], {"remoteStatus": data.get("status", "UNKNOWN"),
        "tasks": tasks, "executionGate": gate,
        "serialNumber": data.get("serial_number", ""), "lastSyncedAt": records.now().isoformat()})
