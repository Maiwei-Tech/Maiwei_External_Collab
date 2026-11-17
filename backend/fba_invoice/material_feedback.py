"""用户恢复资料检查的进度及结果发件箱；保存在原请求，不回补历史通知。"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import logging
import os
from pathlib import PurePosixPath
import uuid

from sqlalchemy import func, or_, select, update

from fba_automation import jobs
from fba_automation.tables import deliveries, jobs as automation_jobs
from fba_inbound.db_retry import retry_deadlock
from . import material_requests as service
from .online_tables import requests

log = logging.getLogger(__name__)
ACTIVE = {"ACTIVE", "PENDING", "SENDING"}


def append(payload, invoice, auto, next_attempt, stamp, recipient):
    """仅在成功入队的同一事务内调用；重复点击不会生成第二个 UUID。"""
    if not invoice["serial_number"] or str(invoice["instance_code"] or "").startswith("local:"):
        return payload
    from yingdao.shipping_order import approval_links
    links = approval_links(invoice["instance_code"])
    data = deepcopy(payload)
    feedback = data.setdefault("feedback", {"entries": []})
    feedback["entries"].append({
        "id": str(uuid.uuid4()), "state": "ACTIVE", "owner_uid": invoice["owner_feishu_uid"],
        "recipient_open_id": recipient, "instance_code": invoice["instance_code"],
        "base_attempt": invoice["attempt_count"], "invoice_attempt": next_attempt,
        "auto_job_id": auto["id"] if auto else None,
        "auto_attempt": auto["attempt"] + 1 if auto else None,
        "failures": 0,
        "view": {"stage": "queued", "title": "已提交，等待重新检查", "detail": "无需重复点击。检查、生成和回传结果会更新在此卡片，并另发一条结果通知。",
                 "submitted_at": stamp.isoformat(sep=" ", timespec="seconds"),
                 "approval_url": links["pc"], "approval_mobile_url": links["mobile"]},
    })
    feedback["active"] = True
    feedback["display"] = True
    
    feedback["repair_until"] = (stamp + timedelta(minutes=2)).isoformat()
    return data


def _view(entry, stage, title, detail, stamp, *, terminal=False, **extra):
    view = {key: value for key, value in entry["view"].items() if key in {"submitted_at", "approval_url", "approval_mobile_url"}}
    view.update(stage=stage, title=title, detail=detail, **extra)
    if terminal:
        previous_time = entry["view"].get("completed_at") if entry["view"].get("stage") == stage else None
        view.setdefault("completed_at", previous_time or stamp.isoformat(sep=" ", timespec="seconds"))
    return view, terminal


def project(conn, entry, invoice, auto, latest, stamp):
    """业务行已锁定；只按本轮、原审批、文件摘要匹配成功证据。"""
    def view(stage, title, detail, **extra):
        return _view(entry, stage, title, detail, stamp, **extra)

    if (invoice["owner_feishu_uid"] != entry["owner_uid"]
            or invoice["instance_code"] != entry["instance_code"]):
        return view("superseded", "本轮已停止", "记录归属或原审批已改变，请在门户核对当前记录。", terminal=True)
    if entry["auto_job_id"]:
        if not auto or auto["attempt"] != entry["auto_attempt"] or auto["status"] == jobs.MANUAL or auto["inputs"].get("amazonVoided"):
            return view("superseded", "本轮已停止", "任务已进入另一轮处理或转人工，请查看当前记录。", terminal=True)
        actual = auto["inputs"].get("invoiceAttempt")
        if entry["invoice_attempt"] is None and actual and actual > entry["base_attempt"]:
            entry["invoice_attempt"] = actual
        if entry["invoice_attempt"] is None:
            if auto["status"] in {jobs.FAILED, jobs.PARTIAL, jobs.UNKNOWN, jobs.COMPLETED}:
                return view("failed", "本轮未能完成", "任务在发票生成前停止，请打开详情查看失败步骤；已建货件和箱标仍保留。", terminal=True)
            return view("queued" if auto["status"] == jobs.QUEUED else "checking", "正在等待处理" if auto["status"] == jobs.QUEUED else "正在重新检查资料", "无需重复点击，完成后会通知你。")
    target = entry["invoice_attempt"]
    if invoice["attempt_count"] != target:
        interrupted = latest and latest["status"] == "SOURCE_FAILED" and invoice["status"] == "FAILED"
        return view("failed" if interrupted else "superseded", "本轮未能完成" if interrupted else "本轮已停止",
                    "执行中断，请在原资料卡片重新检查。" if interrupted else "发票已有另一轮处理，请在门户查看当前记录。", terminal=True)
    if latest and latest["invoice_attempt"] == target and latest["status"] == "WAITING_DATA":
        return view("missing", "检查完成，仍有资料待补齐", "请按缺项更新在线表，再点击原资料卡片的重新生成按钮。", terminal=True,
                    issues=latest["issues"] or [])
    if invoice["status"] == "FAILED":
        return view("failed", "发票未生成", "读取资料或生成文件时失败，请在原资料卡片重新检查；详细原因见门户。", terminal=True)
    if invoice["status"] == "DONE":
        filename = PurePosixPath(str(invoice["file_path"] or "")).name
        delivery = conn.execute(select(deliveries.c.state, deliveries.c.comment_id, deliveries.c.updated_at).where(
            deliveries.c.instance_code == entry["instance_code"], deliveries.c.kind == "invoice",
            deliveries.c.file_sha256 == invoice["file_sha256"],
        )).mappings().first() if invoice["file_sha256"] else None
        if delivery and delivery["state"] == "SENT" and str(delivery["comment_id"] or "").strip() and invoice["file_sha256"]:
            return view("success", "发票已生成并回传原审批", "已确认发票附件发布到原审批评论，可点击下方按钮查看。", terminal=True,
                        filename=filename, completed_at=delivery["updated_at"].isoformat(sep=" ", timespec="seconds"))
        if delivery and delivery["state"] == "UNKNOWN" or auto and auto["status"] == jobs.UNKNOWN:
            return view("delivery_unknown", "发票已生成，回传结果待核实", "请先查看原审批附件或联系管理员核实，避免重复生成或发送。", terminal=True, filename=filename)
        if delivery and delivery["state"] == "SENDING":
            if delivery["updated_at"] < stamp - timedelta(minutes=15):
                return view("delivery_unknown", "发票已生成，回传尚未确认", "回传长时间未确认，请先查看原审批或联系管理员核实。", terminal=True, filename=filename)
            return view("returning", "发票已生成，正在回传审批", "请稍候，确认原审批收到附件后会通知你。", filename=filename)
        if (delivery and delivery["state"] == "FAILED" or invoice["error_message"]
                or auto and auto["status"] in {jobs.FAILED, jobs.PARTIAL}):
            return view("delivery_failed", "发票已生成，回传未完成", "文件已保留，请在门户查看回传失败步骤并补发原文件，无需重新生成。", terminal=True, filename=filename)
        from .service import comment_disabled
        if comment_disabled():
            return view("file_only", "发票已生成，未回传审批", "当前环境已关闭审批回传，可在门户查看文件。", terminal=True, filename=filename)
        if invoice["updated_at"] < stamp - timedelta(minutes=15):
            return view("delivery_unknown", "发票已生成，回传尚未确认", "尚未取得回传成功记录，请先查看原审批或联系管理员核实。", terminal=True, filename=filename)
        return view("returning", "发票已生成，正在回传审批", "请稍候，确认原审批收到附件后会通知你。", filename=filename)
    if invoice["status"] == "QUEUED":
        return view("queued", "已提交，等待重新检查", "无需重复点击，完成后会通知你。")
    step = (auto["step"] if auto else invoice["step"]) or ""
    generating = any(word in step for word in ("填写", "填入", "写入", "保存发票"))
    return view("generating" if generating else "checking", "资料检查通过，正在生成发票" if generating else "正在重新检查资料",
                "无需重复点击，完成后会通知你。")


def _candidates(engine, limit=25, *, sending=False):
    
    with engine.connect() as conn:
        statement = select(requests.c.id, requests.c.invoice_id,
            requests.c.payload["feedback"].label("feedback")).where(
                requests.c.payload["feedback"]["active"].as_boolean() == True,
            )
        if sending:
            statement = statement.where(or_(*(func.json_contains(requests.c.payload,
                '{"state":"' + state + '"}', "$.feedback.entries") == 1 for state in ("PENDING", "SENDING"))))
        return list(conn.execute(statement.order_by(requests.c.updated_at, requests.c.id).limit(limit)).mappings())


def _save(conn, row, entries, stamp, **values):
    feedback = {**row["payload"]["feedback"], "entries": entries}
    repairing = feedback.get("repair_until") and datetime.fromisoformat(feedback["repair_until"]) > stamp
    if not repairing:
        feedback.pop("repair_until", None)
    feedback["active"] = bool(repairing) or any(e["state"] in ACTIVE for e in entries)
    if feedback != row["payload"]["feedback"]:
        values["payload"] = {**row["payload"], "feedback": feedback}
    conn.execute(update(requests).where(requests.c.id == row["id"]).values(updated_at=stamp, **values))


def _lock_jobs(conn, ids):
    if not ids:
        return {}
    rows = conn.execute(select(automation_jobs.c.id, automation_jobs.c.attempt,
        automation_jobs.c.status, automation_jobs.c.step,
        automation_jobs.c.inputs["invoiceAttempt"].as_integer().label("invoice_attempt"),
        automation_jobs.c.inputs["amazonVoided"].as_boolean().label("voided"),
    ).where(automation_jobs.c.id.in_(sorted(ids))).with_for_update()).mappings()
    return {row["id"]: {**row, "inputs": {"invoiceAttempt": row["invoice_attempt"], "amazonVoided": row["voided"]}}
            for row in rows}


@retry_deadlock
def refresh_one(engine, candidate):
    entries = candidate["feedback"]["entries"]
    auto_ids = {e["auto_job_id"] for e in entries if e["state"] in {"ACTIVE", "PENDING"} and e["auto_job_id"]}
    with engine.begin() as conn:
        autos = _lock_jobs(conn, auto_ids)
        invoice = service._invoice(conn, candidate["invoice_id"])
        row = conn.execute(select(requests).where(requests.c.id == candidate["id"]).with_for_update()).mappings().one()
        latest = conn.execute(select(requests.c.status, requests.c.invoice_attempt,
            requests.c.payload["issues"].label("issues")).where(requests.c.invoice_id == row["invoice_id"],
                requests.c.status != "GENERATED").order_by(requests.c.invoice_attempt.desc()).limit(1)).mappings().first()
        entries = deepcopy(row["payload"]["feedback"]["entries"])
        stamp = jobs.db_now(conn)
        changed = False
        for entry in entries:
            if entry["state"] not in {"ACTIVE", "PENDING"}:
                continue
            
            if entry["auto_job_id"] and entry["auto_job_id"] not in autos:
                continue
            view, terminal = project(conn, entry, invoice, autos.get(entry["auto_job_id"]), latest, stamp)
            changed |= entry is entries[-1] and view != entry["view"]
            entry["view"] = view
            entry["state"] = "PENDING" if terminal else "ACTIVE"
            if (invoice["owner_feishu_uid"] != entry["owner_uid"]
                    or invoice["instance_code"] != entry["instance_code"]):
                entry["state"] = "CANCELLED"
        repairing = row["payload"]["feedback"].get("repair_until") and entries[-1]["state"] != "ACTIVE"
        values = service.notification_change(row) if (changed or repairing) and row["status"] != "SUPERSEDED" else {}
        _save(conn, row, entries, stamp, **values)


def refresh(engine):
    candidates = _candidates(engine)
    for candidate in candidates:
        refresh_one(engine, candidate)
    return len(candidates)


@retry_deadlock
def claim(engine):
    for candidate in _candidates(engine, sending=True):
        auto_ids = {e["auto_job_id"] for e in candidate["feedback"]["entries"]
                    if e["state"] == "PENDING" and e["auto_job_id"]}
        with engine.begin() as conn:
            autos = _lock_jobs(conn, auto_ids)
            invoice = service._invoice(conn, candidate["invoice_id"])
            row = conn.execute(select(requests).where(requests.c.id == candidate["id"])
                               .with_for_update(skip_locked=True)).mappings().first()
            if not row:
                continue
            latest = conn.execute(select(requests.c.status, requests.c.invoice_attempt,
                requests.c.payload["issues"].label("issues")).where(requests.c.invoice_id == row["invoice_id"],
                    requests.c.status != "GENERATED").order_by(requests.c.invoice_attempt.desc()).limit(1)).mappings().first()
            entries = deepcopy(row["payload"]["feedback"]["entries"])
            stamp = jobs.db_now(conn)
            item = None
            changed = False
            for entry in entries:
                if entry["state"] == "SENDING" and datetime.fromisoformat(entry["until"]) <= stamp:
                    entry.update(state="UNKNOWN", error="结果通知发送中断，需人工核实，未自动重发")
                if entry["state"] == "PENDING" and (not entry.get("until") or datetime.fromisoformat(entry["until"]) <= stamp):
                    if entry["auto_job_id"] and entry["auto_job_id"] not in autos:
                        continue
                    if (invoice["owner_feishu_uid"] != entry["owner_uid"]
                            or invoice["instance_code"] != entry["instance_code"]):
                        entry["view"], _ = project(conn, entry, invoice, autos.get(entry["auto_job_id"]), latest, stamp)
                        changed |= entry is entries[-1]
                        entry["state"] = "CANCELLED"
                        continue  
                    view, terminal = project(conn, entry, invoice, autos.get(entry["auto_job_id"]), latest, stamp)
                    changed |= entry is entries[-1] and view != entry["view"]
                    entry["view"] = view
                    if not terminal:
                        entry["state"] = "ACTIVE"
                        continue
                    entry.update(state="SENDING", token=str(uuid.uuid4()), until=(stamp + timedelta(minutes=2)).isoformat())
                    item = entry
                    break
            values = service.notification_change(row) if changed and row["status"] != "SUPERSEDED" else {}
            _save(conn, row, entries, stamp, **values)
            if item:
                return dict(row), item
    return None


def deliver(engine):
    claimed = claim(engine)
    if not claimed:
        return False
    row, entry = claimed
    transmitting = False
    try:
        from feishu.client import get_verified_athena_client
        from feishu.service import send_card
        from .material_notifications import _recipient, render_result
        client = get_verified_athena_client()
        recipient = entry.get("recipient_open_id") or _recipient(client, entry["owner_uid"])
        card = render_result(row, entry)
        transmitting = True
        result = send_card(recipient, card, "open_id", client=client, message_uuid=entry["id"])
    except Exception as error:
        result = {"ok": False, "uncertain": transmitting, "code": type(error).__name__}
    if result.get("ok") and not result.get("message_id"):
        result = {"ok": False, "uncertain": True}
    with engine.begin() as conn:
        current = conn.execute(select(requests).where(requests.c.id == row["id"]).with_for_update()).mappings().one()
        entries = deepcopy(current["payload"]["feedback"]["entries"])
        for item in entries:
            if item["id"] != entry["id"] or item.get("token") != entry["token"] or item["state"] != "SENDING":
                continue
            item["failures"] += int(not result.get("ok"))
            item["state"] = "SENT" if result.get("ok") else "UNKNOWN" if result.get("uncertain") else (
                "PENDING" if item["failures"] < 3 else "FAILED")
            item["message_id"] = result.get("message_id")
            item["error"] = None if result.get("ok") else "结果通知未确认成功，请在门户核对；未知发送不自动重发"
            item["until"] = (jobs.db_now(conn) + timedelta(minutes=1)).isoformat() if item["state"] == "PENDING" else None
        _save(conn, current, entries, jobs.db_now(conn))
    return True


def tick():
    """与同步生成消费者分开调度，生成文件时也能更新进度。"""
    from .online_settings import enabled, require_schema
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip() != "scheduler" or not enabled():
        return
    from listing.db import get_db_engine
    engine = get_db_engine()
    try:
        require_schema(engine)
        refresh(engine)
        from .material_notifications import deliver as update_original
        update_original(engine)
        deliver(engine)
    except Exception as error:
        log.error("event=fba_invoice.feedback_tick.failed error_type=%s", type(error).__name__)
