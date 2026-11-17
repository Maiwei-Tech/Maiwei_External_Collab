"""管理员提交记录视图：合并真实任务与未接单事件，不写发货队列。"""
from datetime import datetime, timedelta
import re
from sqlalchemy import select, union_all, literal, func, text
from . import jobs
from .tables import jobs as job_table, events
from .errors import AutomationError


def rejected(row):
    detail = row["detail"] or {}
    manual = detail.get("manualRunId")
    code = detail.get("code", "SUBMISSION_FAILED")
    if code == "MANUAL_RUN_CONFLICT":
        next_step = "在 FBA 补货入库页面处理已有人工记录，不要重复提交自动服务。"
    elif code == "MANUAL_INVOICE_CONFLICT":
        next_step = "从原服务商发票页面处理已有发票，不要重复提交自动服务。"
    elif code == "APPROVAL_RUN_CONFLICT":
        next_step = "按审批号查看原自动任务或门户货件记录，继续处理原记录；不要换打包表重复创建。"
    elif code == "INFRASTRUCTURE_UNAVAILABLE":
        next_step = "点「重新提交自动发货」，系统会使用本次审批号和原 Excel。"
    else:
        next_step = "根据失败原因修正后重新提交审批编号和原件。"
    related_url = "/fba-inbound/index" if code == "MANUAL_RUN_CONFLICT" else None
    if related_url and manual:
        
        related_url += "?runId=" + str(int(manual))
    return dict(recordType="request", requestId=detail.get("requestId") or row["id"],
        eventId=row["id"], jobId="", clientId=detail.get("clientId", ""),
        serialNumber=detail.get("serialNumber") or "未记录", shopName=detail.get("shopName") or "未记录",
        vendor=detail.get("vendor"), status="REJECTED", step=row["message"],
        shipmentCodes=[], createdAt=row["created_at"], updatedAt=row["created_at"],
        filename=detail.get("filename") or "未记录", error={"code": code, "message": row["message"]},
        manualRunId=manual, nextStep=next_step, allowedActions=[],
        duplicateMskus=detail.get("duplicateMskus") or [],
        relatedUrl=related_url,
        notifyState=row["notify_state"])


def _with_manual_results(engine, records):
    """未接单时没有计划指纹；仅为同审批、同店铺唯一人工记录补充只读结果。"""
    candidates = [item for item in records if item["shopName"] != "未记录" and item["serialNumber"] != "未记录"]
    if not candidates:
        return records
    conditions, params = [], {}
    for index, item in enumerate(candidates):
        conditions.append(f"(shop_name=:shop{index} AND serial_number=:serial{index})")
        params.update({f"shop{index}": item["shopName"], f"serial{index}": item["serialNumber"]})
    with engine.connect() as conn:
        matches = conn.execute(text(
            "SELECT id, shop_name, serial_number, plan_fingerprint, owner_feishu_uid, automation_job_id, "
            "status, step, completed_at, inbound_plan_id, "
            "shipment_confirmation_ids, destination_warehouse_ids FROM fba_shipment_run "
            "WHERE " + " OR ".join(conditions)
        ), params).mappings().all()
        automatic_ids = {run["automation_job_id"] for run in matches if run["automation_job_id"]}
        transferred = {row["id"]: row for row in conn.execute(select(job_table).where(
            job_table.c.id.in_(automatic_ids), job_table.c.status == jobs.MANUAL,
        )).mappings()} if automatic_ids else {}
    from fba_inbound.runs import CONFIRMATION_REVIEW, _row_to_dict

    def is_manual(run):
        if not run["automation_job_id"]:
            return True
        
        task = transferred.get(run["automation_job_id"])
        if not task:
            return False
        owner = task["owner_feishu_uid"] or (task["inputs"].get("manualTakeover") or {}).get("owner")
        return (
            (task["shop_name"], task["serial_number"], task["plan_fingerprint"]) ==
            (run["shop_name"], run["serial_number"], run["plan_fingerprint"])
            and (not task["run_id"] or task["run_id"] == run["id"])
            and (not owner or owner == run["owner_feishu_uid"])
        )

    matches = [run for run in matches if is_manual(run)]

    for item in candidates:
        
        linked = [run for run in matches if (
            (run["shop_name"], run["serial_number"]) == (item["shopName"], item["serialNumber"])
            and (not item["manualRunId"] or run["id"] == item["manualRunId"])
        )]
        linked = jobs._manual_result_candidates(linked)
        if len(linked) != 1:
            if linked:
                item["nextStep"] = "同一审批和店铺有多条门户记录，请到 FBA 补货入库核对已有货件。"
                item["relatedUrl"] = "/fba-inbound/index"
            continue
        run = _row_to_dict(linked[0])
        codes, warehouses = run["shipment_confirmation_ids"] or [], run["destination_warehouse_ids"] or []
        item["manualRunId"] = run["id"]
        item["manualRun"] = dict(runId=run["id"], status=run["status"] or "",
                                 inboundPlanId=run["inbound_plan_id"], shipmentCodes=codes, warehouses=warehouses,
                                 confirmationNeedsReview=run["step"] == CONFIRMATION_REVIEW)
        item["shipmentCodes"] = codes
        item["artifacts"] = {"warehouses": warehouses}
        item["relatedUrl"] = "/fba-inbound/index?runId=" + str(run["id"])
        if run["step"] == CONFIRMATION_REVIEW:
            item["nextStep"] = "门户确认结果待核实，请查看关联记录核对 Amazon 结果，不要重新提交或重新规划。"
        elif codes:
            item["nextStep"] = "门户已有货件，后续请从关联的 FBA 补货入库记录处理。原自动提交的失败原因仅作历史保留。"
        else:
            item["nextStep"] = "已关联门户记录，请从 FBA 补货入库继续处理，避免重复提交自动服务。"
    return records


def _request_conditions():
    return [events.c.job_id.is_(None), events.c.kind == "error",
            events.c.detail["requestId"].as_string().is_not(None)]


def request_event(engine, event_id):
    with engine.connect() as conn:
        row = conn.execute(select(events).where(events.c.id == event_id, *_request_conditions())).mappings().first()
    if not row:
        raise AutomationError("NOT_FOUND", "找不到提交记录")
    return row


def request_detail(engine, row):
    item = _with_manual_results(engine, [rejected(row)])[0]
    if item["error"]["code"] != "INFRASTRUCTURE_UNAVAILABLE" or item["relatedUrl"]:
        return item
    detail = row["detail"]
    if not (re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", item["requestId"])
            and re.fullmatch(r"\d{12,20}", item["serialNumber"]) and item["clientId"]
            and len(item["filename"]) <= 255 and re.fullmatch(r"[^/\\\x00-\x1f]+\.xlsx?", item["filename"], re.I)):
        item["nextStep"] = "这条记录缺少原提交信息，请从原审批重新提交。"
        return item
    
    with engine.connect() as conn:
        candidates = conn.execute(select(job_table.c.id, job_table.c.shop_name, job_table.c.filename,
            job_table.c.client_id, job_table.c.file_sha256).where(
            job_table.c.client_id == item["clientId"], job_table.c.serial_number == item["serialNumber"],
        )).mappings().all()
    same_scope = [job for job in candidates if job["client_id"] == item["clientId"]
                  and (not detail.get("shopName") or job["shop_name"] == detail["shopName"])]
    matched = [job for job in same_scope if job["id"] == item["requestId"]] or [
        job for job in same_scope if job["filename"] == item["filename"]
        and (not detail.get("fileSha256") or job["file_sha256"] == detail["fileSha256"])
    ]
    if len(matched) == 1:
        item["relatedJobId"] = matched[0]["id"]
        item["nextStep"] = "系统已接单，点「查看自动任务」查看进度。"
    elif matched:
        item["nextStep"] = "该审批已有多条同名任务，请在任务列表按审批号查看。"
    else:
        item["allowedActions"] = ["resubmit"]
    return item


def get_request(engine, event_id):
    return request_detail(engine, request_event(engine, event_id))


def list_records(engine, *, status=None, serial=None, shop=None, start=None, end=None, page=1, page_size=20):
    combined = union_all(
        select(job_table.c.id.label("id"), literal("job").label("kind"), job_table.c.status.label("status"),
               job_table.c.serial_number.label("serial"), job_table.c.shop_name.label("shop"),
               job_table.c.created_at.label("created"), job_table.c.updated_at.label("updated")),
        select(events.c.id, literal("request"), literal("REJECTED"),
               events.c.detail["serialNumber"].as_string(), events.c.detail["shopName"].as_string(),
               events.c.created_at, events.c.created_at).where(*_request_conditions()),
    ).subquery()
    conditions = []
    for column, value in ((combined.c.status, status), (combined.c.serial, serial), (combined.c.shop, shop)):
        if value:
            conditions.append(column == value)
    if start:
        conditions.append(combined.c.created >= datetime.combine(start, datetime.min.time()))
    if end:
        conditions.append(combined.c.created < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    with engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(combined).where(*conditions)).scalar_one()
        rows = conn.execute(select(combined).where(*conditions).order_by(
            combined.c.updated.desc(), combined.c.kind, combined.c.id.desc()
        ).offset((page - 1) * page_size).limit(page_size)).mappings().all()
        job_ids = [r["id"] for r in rows if r["kind"] == "job"]
        request_ids = [r["id"] for r in rows if r["kind"] == "request"]
        task_rows = {r["id"]: dict(r) for r in conn.execute(select(job_table).where(job_table.c.id.in_(job_ids))).mappings()} if job_ids else {}
        request_rows = {r["id"]: dict(r) for r in conn.execute(select(events).where(events.c.id.in_(request_ids))).mappings()} if request_ids else {}
    task_data = {item["jobId"]: item for item in jobs.read_states(engine, list(task_rows.values()))}
    request_data = {item["eventId"]: item for item in _with_manual_results(
        engine, [rejected(row) for row in request_rows.values()])}
    return {"total": total, "items": [
        {**task_data[r["id"]], "recordType": "job"} if r["kind"] == "job"
        else request_data[r["id"]] for r in rows]}
