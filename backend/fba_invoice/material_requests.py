"""补资料的持久状态；与自动任务/发票在同一业务库内原子切换。"""
from __future__ import annotations

import uuid

from sqlalchemy import insert, inspect, select, text, update
from sqlalchemy.exc import NoInspectionAvailable

from fba_automation import guard, jobs
from fba_automation.tables import jobs as automation_jobs
from fba_automation.errors import AutomationError, LeaseLost
from .online_tables import requests

WAITING = "WAITING_DATA"
PENDING = {WAITING, "SOURCE_FAILED", "QUEUED", "DISPATCHED"}


class MaterialsResumeRequired(AutomationError):
    def __init__(self):
        super().__init__("MATERIALS_RESUME_REQUIRED", "这份发票有未完成的在线补资料任务，请在原记录重新检查资料；不能改用 NAS 重做")


def available(engine, *, conn=None):
    """独立于取源开关检查持久请求；迁移前的 NAS 流程仍可运行。"""
    try:
        return inspect(conn if conn is not None else engine).has_table(requests.name)
    except NoInspectionAvailable:
        return False


def pending(engine, invoice_id, *, conn=None):
    if not available(engine, conn=conn):
        return None
    statement = select(requests.c.id, requests.c.status).where(
        requests.c.invoice_id == invoice_id, requests.c.status != "GENERATED").order_by(
        requests.c.invoice_attempt.desc()).limit(1)
    if conn is None:
        with engine.connect() as reader:
            row = reader.execute(statement).mappings().first()
    else:
        row = conn.execute(statement.with_for_update()).mappings().first()
    return dict(row) if row and row["status"] in PENDING else None


def _invoice(conn, invoice_id):
    row = conn.execute(text("SELECT * FROM fba_invoice_run WHERE id=:id FOR UPDATE"),
                       {"id": invoice_id}).mappings().first()
    if not row:
        raise AutomationError("NOT_FOUND", "找不到发票记录")
    return dict(row)


def latest(engine, invoice_id):
    with engine.connect() as conn:
        row = conn.execute(select(requests).where(requests.c.invoice_id == invoice_id, requests.c.status != "GENERATED")
                           .order_by(requests.c.invoice_attempt.desc()).limit(1)).mappings().first()
    return dict(row) if row else None


def get(engine, request_id):
    with engine.connect() as conn:
        row = conn.execute(select(requests).where(requests.c.id == request_id)).mappings().first()
    return dict(row) if row else None


def _payload(invoice, evidence, issues):
    return {"serialNumber": invoice["serial_number"], "shopName": invoice["shop_name"],
            "vendor": invoice["vendor"], "department": invoice["department"], "country": invoice["country"],
            "source": evidence, "issues": [i.to_json() for i in issues]}


def notification_change(row):
    """业务推进不能清掉未知发送；已知消息可安全排队更新。"""
    state = "PENDING" if row["message_id"] else (
        row["notification_state"] if row["notification_state"] in {"SENDING", "UNKNOWN"} else "NONE")
    return {"notification_state": state, "notification_failures": 0,
            "notification_error": row["notification_error"] if state == "UNKNOWN" else None,
            "notification_until": row["notification_until"] if state == "SENDING" else None}


def record_generated(engine, invoice_id, attempt, evidence):
    """正式发布前先持久化已使用的资料版本，失败时不能继续发布。"""
    if not evidence:
        return
    with engine.begin() as conn:
        guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice_id)
        invoice = _invoice(conn, invoice_id)
        if invoice["attempt_count"] != attempt or invoice["status"] != "RUNNING":
            raise LeaseLost()
        stamp = jobs.db_now(conn)
        conn.execute(insert(requests).values(
            id=str(uuid.uuid4()), invoice_id=invoice_id, invoice_attempt=attempt,
            auto_job_id=guard.current_job(), owner_uid=invoice["owner_feishu_uid"], status="GENERATED",
            payload=_payload(invoice, evidence, []), notification_state="NONE", notification_attempts=0,
            created_at=stamp, updated_at=stamp,
        ))


def generated_source(engine, invoice_id, attempt):
    with engine.connect() as conn:
        row = conn.execute(select(requests.c.payload).where(requests.c.invoice_id == invoice_id,
                                                            requests.c.invoice_attempt == attempt)).first()
    return (row[0].get("source") or {}) if row else {}


def wait(engine, invoice_id, attempt, error):
    request_id = str(uuid.uuid4())
    with engine.begin() as conn:
        
        guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice_id)
        invoice = _invoice(conn, invoice_id)
        if invoice["attempt_count"] != attempt or invoice["status"] != "RUNNING":
            raise LeaseLost()
        previous = conn.execute(select(requests).where(requests.c.invoice_id == invoice_id, requests.c.status != "GENERATED")
                                .order_by(requests.c.invoice_attempt.desc()).limit(1).with_for_update()).mappings().first()
        stamp = jobs.db_now(conn)
        auto_id = guard.current_job()
        message_id = previous["message_id"] if previous else None
        recipient = previous["recipient_open_id"] if previous else None
        if previous and previous["owner_uid"] != invoice["owner_feishu_uid"]:
            message_id, recipient = None, None
        if previous:
            conn.execute(update(requests).where(requests.c.id == previous["id"]).values(
                status="SUPERSEDED", notification_state=(previous["notification_state"]
                    if previous["notification_state"] in {"SENDING", "UNKNOWN"} else "NONE"), updated_at=stamp,
            ))
        conn.execute(insert(requests).values(
            id=request_id, invoice_id=invoice_id, invoice_attempt=attempt, auto_job_id=auto_id,
            owner_uid=invoice["owner_feishu_uid"], status=WAITING,
            payload=_payload(invoice, error.evidence, error.issues), message_id=message_id,
            recipient_open_id=recipient, notification_state="PENDING" if invoice["serial_number"] else "NONE", notification_attempts=0,
            created_at=stamp, updated_at=stamp,
        ))
        conn.execute(text("UPDATE fba_invoice_run SET status=:status,step=:step,error_message=NULL,"
                          "updated_at=NOW(6) WHERE id=:id AND attempt_count=:attempt"),
                     {"status": WAITING, "step": str(error)[:100], "id": invoice_id, "attempt": attempt})
        if auto_id:
            row = conn.execute(select(automation_jobs).where(automation_jobs.c.id == auto_id)).mappings().one()
            conn.execute(update(automation_jobs).where(automation_jobs.c.id == auto_id,
                                                       automation_jobs.c.version == row["version"]).values(
                status=WAITING, step="等待补齐产品资料", error_code=None, error_message=None,
                inputs={**row["inputs"], "materialRequestId": request_id,
                        "materialIssues": [i.to_json() for i in error.issues]},
                version=row["version"] + 1, lease_owner=None, lease_until=None,
                lock_active=True, updated_at=stamp,
            ))
            jobs.event_in_transaction(conn, auto_id, "info", "等待补齐产品资料",
                                      detail={"requestId": request_id, "issueCount": len(error.issues)})
    return request_id


def complete(engine, invoice, attempt, evidence):
    if not evidence:
        return
    with engine.begin() as conn:
        guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice["id"])
        current = _invoice(conn, invoice["id"])
        if current["attempt_count"] != attempt or current["status"] != "DONE":
            return
        stamp = jobs.db_now(conn)
        old = list(conn.execute(select(requests).where(requests.c.invoice_id == invoice["id"],
                                                       requests.c.status.in_([WAITING, "QUEUED", "DISPATCHED", "SOURCE_FAILED"]))
                                .with_for_update()).mappings())
        for row in old:
            conn.execute(update(requests).where(requests.c.id == row["id"]).values(
                status="DONE", updated_at=stamp, **notification_change(row),
            ))
        exists = conn.execute(select(requests.c.id).where(requests.c.invoice_id == invoice["id"],
                                                          requests.c.invoice_attempt == attempt)).first()
        if not exists:
            conn.execute(insert(requests).values(
                id=str(uuid.uuid4()), invoice_id=invoice["id"], invoice_attempt=attempt,
                auto_job_id=guard.current_job(), owner_uid=current["owner_feishu_uid"], status="DONE",
                payload=_payload(current, evidence, []), notification_state="NONE", notification_attempts=0,
                created_at=stamp, updated_at=stamp,
            ))
        else:
            conn.execute(update(requests).where(requests.c.invoice_id == invoice["id"],
                                                requests.c.invoice_attempt == attempt).values(
                status="DONE", updated_at=stamp,
            ))


def _use_portal_shipment(conn, run, invoice, portal_run_id):
    from fba_automation.handoff import _codes
    from fba_inbound.amazon_void import marker

    codes = _codes(run)
    if (not run or run["id"] != invoice["run_id"] or marker(run)
            or run["status"] != "COMPLETED" or len(codes) != 1
            or run["owner_feishu_uid"] != invoice["owner_feishu_uid"]
            or run["serial_number"] != invoice["serial_number"]
            or run["plan_fingerprint"] != invoice["plan_fingerprint"]
            or (run["invoice_vendor"] and run["invoice_vendor"] != invoice["vendor"])):
        raise AutomationError("STATE_CHANGED", "请在当前已创建的门户货件上发送箱标后继续生成发票")
    if codes[0] != invoice["fba_code"]:
        if portal_run_id != run["id"] or not run["plan_file"]:
            raise AutomationError("STATE_CHANGED", "货件号已更换，请从新货件发送箱标以生成对应发票")
        conn.execute(text("UPDATE fba_invoice_run SET fba_code=:code,plan_file=:file,"
                          "file_path=NULL,file_sha256=NULL,file_bytes=NULL WHERE id=:id"),
                     {"code": codes[0], "file": run["plan_file"], "id": invoice["id"]})


def resume(engine, request_id, *, actor_uid=None, actor_open_id=None, admin=False, portal_run_id=None,
           notify_result=False):
    from .online_settings import enabled
    if not enabled():
        raise AutomationError("SERVICE_DISABLED", "在线资料服务暂未开启，请联系管理员")
    snapshot = get(engine, request_id)
    if not snapshot:
        raise AutomationError("NOT_FOUND", "找不到补资料请求")
    if not admin and not (actor_uid and actor_uid == snapshot["owner_uid"] or
                          actor_open_id and actor_open_id == snapshot["recipient_open_id"]):
        raise AutomationError("FORBIDDEN", "只有本票资料负责人可以恢复生成")
    auto = jobs.get(engine, snapshot["auto_job_id"]) if snapshot["auto_job_id"] else None
    if auto:
        jobs.assert_not_voided(engine, auto)
    context = jobs._approval_transaction(engine, auto["shop_name"], auto["serial_number"]) if auto else engine.begin()
    with context as conn:
        run_id = auto["run_id"] if auto else (portal_run_id or conn.scalar(text(
            "SELECT run_id FROM fba_invoice_run WHERE id=:id"
        ), {"id": snapshot["invoice_id"]}))
        run = conn.execute(text("SELECT * FROM fba_shipment_run WHERE id=:id FOR UPDATE"),
                           {"id": run_id}).mappings().first() if run_id else None
        if auto:
            auto = dict(conn.execute(select(automation_jobs).where(automation_jobs.c.id == auto["id"])
                                     .with_for_update()).mappings().one())
        else:
            guard.assert_manual_allowed(engine, conn=conn, invoice_id=snapshot["invoice_id"])
        invoice = _invoice(conn, snapshot["invoice_id"])
        request = conn.execute(select(requests).where(requests.c.id == request_id).with_for_update()).mappings().one()
        newest = conn.execute(select(requests.c.id).where(requests.c.invoice_id == invoice["id"], requests.c.status != "GENERATED")
                              .order_by(requests.c.invoice_attempt.desc()).limit(1)).scalar_one()
        if newest != request_id:
            raise AutomationError("STATE_CHANGED", "此卡片已有新一轮资料检查，请查看最新状态")
        
        transferred = bool(auto and request["auto_job_id"] and auto["status"] == jobs.MANUAL)
        if not request["auto_job_id"]:
            auto = None  
        if portal_run_id and auto and not transferred:
            raise AutomationError("STATE_CHANGED", "自动任务仍在处理这份发票，请先核对货件")
        if request["status"] in {"QUEUED", "DISPATCHED"} and not transferred:
            return False
        source_failure = request["status"] == "SOURCE_FAILED" and invoice["status"] == "FAILED"
        expected = request["resume_attempt"] if not auto else auto["inputs"].get("invoiceAttempt")
        if source_failure and invoice["attempt_count"] != expected:
            raise AutomationError("STATE_CHANGED", "发票已有新的执行尝试，请查看最新状态")
        waiting = request["status"] == WAITING and invoice["status"] == WAITING
        if transferred and request["status"] in {"QUEUED", "DISPATCHED"}:
            waiting = invoice["status"] in {WAITING, "QUEUED", "RUNNING"} and invoice["attempt_count"] == expected
        if (not (waiting or source_failure)
                or (invoice["attempt_count"] != request["invoice_attempt"] and not source_failure
                    and not (transferred and invoice["attempt_count"] == expected))
                or invoice["owner_feishu_uid"] != request["owner_uid"]):
            raise AutomationError("STATE_CHANGED", "此卡片已完成或已有新一轮资料检查，请查看最新状态")
        if transferred:
            if (auto["lock_active"] or auto["invoice_id"] != invoice["id"]
                    or auto["inputs"].get("materialRequestId") != request_id):
                raise AutomationError("STATE_CHANGED", "请在当前已创建的门户货件上发送箱标后继续生成发票")
        if transferred or portal_run_id:
            _use_portal_shipment(conn, run, invoice, portal_run_id)
        elif not auto and run and run["status"] == "COMPLETED":
            from fba_automation.handoff import _codes
            if _codes(run) and invoice["fba_code"] not in _codes(run):
                raise AutomationError("STATE_CHANGED", "货件号已更换，请从新货件发送箱标以生成对应发票")
        if auto and not transferred:
            if auto["inputs"].get("amazonVoided") or auto.get("error_code") == "JOB_VOIDED":
                raise AutomationError("JOB_VOIDED", "原货件已作废，不能恢复旧任务")
            if (auto["status"] not in ({"FAILED", "PARTIAL_SUCCESS"} if source_failure else {WAITING})
                    or auto["inputs"].get("materialRequestId") != request_id):
                raise AutomationError("STATE_CHANGED", "自动任务已改变，请查看最新状态")
            jobs.queue_retry_in_transaction(conn, auto, actor_uid or actor_open_id or "admin")
            next_attempt = None  
        else:
            next_attempt = invoice["attempt_count"] + 1
            conn.execute(text("UPDATE fba_invoice_run SET status='QUEUED',step='等待重新检查资料',"
                              "attempt_count=:next,error_message=NULL,completed_at=NULL,updated_at=NOW(6) "
                              "WHERE id=:id AND attempt_count=:previous"),
                         {"id": invoice["id"], "next": next_attempt, "previous": invoice["attempt_count"]})
        stamp = jobs.db_now(conn)
        payload = request["payload"]
        if notify_result:
            from .material_feedback import append
            payload = append(payload, invoice, auto if auto and not transferred else None,
                             next_attempt, stamp, request["recipient_open_id"])
        elif payload.get("feedback"):
            payload = {**payload, "feedback": {**payload["feedback"], "display": False}}
        conn.execute(update(requests).where(requests.c.id == request_id).values(
            status="QUEUED", resume_attempt=next_attempt, requested_by=actor_uid or actor_open_id or "admin",
            auto_job_id=None if transferred else request["auto_job_id"],
            payload=payload, updated_at=stamp, **notification_change(request),
        ))
    return True


def source_failed(engine, invoice_id, attempt, message):
    """恢复读取/生成失败时保留再次检查入口，不伪造新一轮产品缺项。"""
    with engine.begin() as conn:
        guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice_id)
        current = _invoice(conn, invoice_id)
        row = conn.execute(select(requests).where(requests.c.invoice_id == invoice_id,
                                                  requests.c.status.in_(["QUEUED", "DISPATCHED"]))
                           .order_by(requests.c.invoice_attempt.desc()).limit(1).with_for_update()).mappings().first()
        if not row or current["attempt_count"] != attempt:
            return
        
        conn.execute(update(requests).where(requests.c.id == row["id"]).values(
            status="SOURCE_FAILED", payload={**row["payload"], "sourceError": message[:500]},
            updated_at=jobs.db_now(conn), **notification_change(row),
        ))


def public(row):
    if not row:
        return None
    evidence = row["payload"].get("source", {})
    summary = {key: evidence[key] for key in ("kind", "spreadsheet_token", "sheet_id", "sheet_title",
                "revision", "settings_version", "vat", "warehouse") if key in evidence}
    return {"id": row["id"], "status": row["status"], "attempt": row["invoice_attempt"],
            "issues": row["payload"].get("issues", []), "source": summary,
            "sourceError": row["payload"].get("sourceError"), "notificationState": row["notification_state"],
            "notificationError": row["notification_error"], "updatedAt": row["updated_at"].isoformat()}
