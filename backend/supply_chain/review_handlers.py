"""Artwork-bot callbacks use the same locked review transaction as the web UI."""
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from auth.models import User
from config import config
from supply_chain import access, review_cards, service
from supply_chain.models import Event, RegistrationJob, Task
from supply_chain.schemas import Review

logger = logging.getLogger(__name__)


def _session():
    from database import SessionLocal
    return SessionLocal()


def toast(message):
    return {"toast": {"type": "error", "content": message}}


def handle(payload, operator):
    try:
        notice_id = int(payload.get("notice_id"))
        version = int(payload.get("version"))
    except (ValueError, TypeError):
        return toast("卡片参数无效，请在 ERP 核对任务")
    decision = payload.get("decision")
    
    
    if decision == "return":
        decision = "reject"
    if decision not in {"approve", "reject", "revise_requirements", "revise_supplier"}:
        return toast("不支持此审核操作")
    app_id = operator.get("app_id")
    
    allowed_apps = {(config.get(key) or {}).get("app_id") for key in ("feishu", "feishu_ops")}
    if not app_id or app_id not in allowed_apps:
        return toast("此卡片只能通过原发送机器人审核")
    db = _session()
    try:
        notice = db.query(Event).filter_by(id=notice_id, action="review_notification").first()
        if not notice:
            return toast("审核记录不存在，请在 ERP 核对")
        
        task = db.query(Task).filter_by(id=notice.task_id).with_for_update().first()
        notice = db.query(Event).filter_by(id=notice_id).populate_existing().with_for_update().one()
        snapshot = notice.snapshot
        identity_matches = any(snapshot.get(saved) and snapshot[saved] == operator.get(key)
                               for saved, key in (("recipient_user_id", "user_id"), ("recipient_open_id", "open_id")))
        if snapshot.get("app_id") != app_id or not identity_matches:
            return toast("只有这条需求对应的运营可以审核")
        if snapshot.get("message_id") and operator.get("open_message_id") != snapshot["message_id"]:
            return toast("消息与审核记录不一致，请在 ERP 核对")
        user = db.get(User, snapshot["recipient_id"])
        if not task or task.workflow_version != 2 or not user or not access.can_review(task, user, db):
            return toast("当前账号已无此任务审核权限，请在 ERP 核对")
        if snapshot.get("version") != version:
            return toast("卡片版本不一致，请打开最新消息")
        if snapshot.get("decision"):
            return review_cards.decided(snapshot)
        if (task.version != version or task.status != "pending_review"
                or task.selected_candidate_id != snapshot.get("candidate_id")):
            return toast("任务已处理或更新，请在 ERP 核对最新状态")
        form = payload.get("form_value") or {}
        reason = form.get("reason", payload.get("input_value", "")) if isinstance(form, dict) else ""
        reason = reason.strip() if isinstance(reason, str) else ""
        if decision != "approve" and (not reason or len(reason) > 300):
            return toast("退回修改或否决产品必须填写原因，最多300字")
        
        review_decision = {"revise_requirements": "return_to_operator", "revise_supplier": "return"}.get(decision, decision)
        if decision == "approve":
            reason = ""
            if task.outcome == "not_found":
                review_decision, reason = "close_failed", "运营确认未找到供应商"
        elif decision == "reject" and task.outcome == "not_found":
            
            review_decision = "close_failed"
        service.review(db, task, user, Review(version=version, decision=review_decision, reason=reason))
        extra = {}
        if review_decision == "approve":
            
            db.flush()
            job = db.query(RegistrationJob).filter_by(task_id=task.id).order_by(RegistrationJob.id.desc()).first()
            if job is not None and job.next_attempt_at is not None:
                extra["register_at"] = job.next_attempt_at.strftime("%m-%d %H:%M")
        notice.snapshot = {**snapshot, "decision": decision, "review_decision": review_decision, "review_reason": reason, **extra,
                           "decided_at": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")}
        card = review_cards.decided(notice.snapshot)
        db.commit()
        return card
    except HTTPException as exc:
        db.rollback()
        return toast(str(exc.detail))
    except Exception as exc:
        db.rollback()
        logger.error("supply_chain.card_review_failed notice_id=%s error_type=%s", notice_id, type(exc).__name__)
        return toast("审核结果待核对，请先到 ERP 查看记录，不要重复提交")
    finally:
        db.close()


def register():
    from feishu.card_actions import register_action
    register_action(review_cards.ACTION, handle)
