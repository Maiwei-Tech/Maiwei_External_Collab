"""备货提醒：工作日逐人汇总、数据库占位防重、仅明确未发送的失败自动重试。"""
from collections import Counter
from datetime import datetime, time, timedelta
import hashlib
import json
import logging
import os
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from company_calendar.rules import is_workday, load_overrides
from config import config
from database import get_db
from digital_work.notifications import verified_client
from feishu.ops_client import EXPECTED_BOT_NAME
from feishu.service import send_card
from feishu.user_map import get_feishu_uid
from restock_board.supply_access import permission, resolve_scope, pilot_sids, TrackScope
from restock_board.supply_jobs import now_cn
from restock_board.supply_reminder_models import RestockReminderSettings as Settings, RestockReminderDelivery as Delivery
from restock_board.supply_reports import task_rows, latest_run, BLOCKS
from restock_board.supply_state import block_keys
from restock_board.supply_tracking_models import RestockTrackTask as Task

log = logging.getLogger(__name__)
router = APIRouter(prefix="/reminders", tags=["备货自动提醒"])
MAX_ATTEMPTS = 3
PURCHASE_BLOCKS = {"purchase_overdue", "purchase_arrival"}
OPERATOR_BLOCKS = set(BLOCKS) - PURCHASE_BLOCKS
STATE_LABELS = {"pending": "等待发送", "sending": "正在发送", "sent": "已发送",
                "retry": "未发送，等待自动重试", "failed": "未发送，今日重试已用完",
                "unknown": "发送结果待核实，不自动重发", "skipped": "暂无待办，本次未发送"}


def require_ready(db):
    tables = inspect(db.get_bind())
    if not all(tables.has_table(m.__tablename__) for m in (Settings, Delivery)):
        raise HTTPException(503, "自动提醒尚未完成系统升级")


def admin(user):
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可配置或预览提醒收件人")


def portal_url():
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    try:
        p = urlsplit(base)
        valid = p.scheme in {"https", "http"} and p.hostname not in {None, "localhost", "127.0.0.1", "0.0.0.0", "::1"} and not p.username and not p.password and not p.query and not p.fragment
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("门户正式访问地址未配置，未发送")
    return base + "/#/restock-tracking/index?view=reports"


def settings_out(row):
    return {"enabled": bool(row and row.enabled), "version": row.version if row else 0,
            "purchaseUserIds": row.purchase_user_ids if row else [], "botName": EXPECTED_BOT_NAME,
            "schedule": "公司工作日10:00起，每15分钟检查至18:00；当天数据更新成功后，每人每天汇总一次"}


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    purchaseUserIds: list[int] = Field(default_factory=list, max_length=20)
    version: int = Field(ge=0)
    previewToken: str = ""
    confirmed: bool = False


def settings_token(body):
    return hashlib.sha256(json.dumps([body.version, body.enabled, sorted(set(body.purchaseUserIds)),
                                     sorted(pilot_sids()), portal_url()], ensure_ascii=False).encode()).hexdigest()


def checked_user(db, user_id):
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise ValueError("收件人不存在或已停用，未发送")
    permission(current_user=user, db=db)
    scope = resolve_scope(user, db)
    uid = get_feishu_uid(user.username)
    if not uid:
        raise ValueError("收件人没有匹配到飞书账号，未发送")
    return user, scope, uid


def draft_for(db, user, scope, purchase_user_ids, now):
    rows = []
    for task, state in task_rows(db, scope, now):
        if task.sid not in pilot_sids():
            continue
        keys = block_keys(state) & ((OPERATOR_BLOCKS if task.owner_user_id == user.id else set()) |
                                   (PURCHASE_BLOCKS if user.id in purchase_user_ids else set()))
        if keys:
            rows.append((task, keys))
    if not rows:
        return None
    counts = Counter(k for _, keys in rows for k in keys)
    name = user.full_name or user.username
    title = f"备货待跟进 · {now:%Y-%m-%d}"
    lines = [f"{name}，你有 {len(rows)} 条备货任务需要跟进。",
             "；".join(f"{BLOCKS[k]} {n} 条" for k, n in counts.items()),
             "同一任务可能同时有采购和发货事项，各项数量可重叠；任务总数已去重。",
             "涉及店铺：" + "、".join(sorted({t.store_name for t, _ in rows})),
             "运营事项请确认建议、办理采购或发货；采购事项请跟进下单和到货；审批事项请跟进当前审批人。",
             "到货待核实表示已到预计日期，尚未核实收货，不等于确认延误。",
             f"采购、审批及库存证据来自 {now:%Y-%m-%d} 的最近一次任务更新；处理期限按当前时间核对。",
             "请打开备货跟踪的“卡点报表”查看明细。此提醒不创建采购或发货单。"]
    content = "\n".join(lines)
    url = portal_url()
    card = {"schema": "2.0", "header": {"title": {"tag": "plain_text", "content": title}, "template": "blue"},
            "body": {"elements": [{"tag": "div", "text": {"tag": "plain_text", "content": content}},
                {"tag": "button", "text": {"tag": "plain_text", "content": "查看备货卡点"}, "type": "primary",
                 "behaviors": [{"type": "open_url", "default_url": url}]}]}}
    return {"title": title, "content": content, "url": url, "card": card,
            "taskIds": [t.id for t, _ in rows], "counts": dict(counts)}


def safe_error(exc):
    if isinstance(exc, HTTPException) and exc.status_code in (401, 403):
        return "收件人的备货菜单或数据权限未通过，未发送"
    if isinstance(exc, ValueError) and str(exc) in {
            "收件人不存在或已停用，未发送", "收件人没有匹配到飞书账号，未发送", "门户正式访问地址未配置，未发送"}:
        return str(exc)
    return "机器人身份、账号映射或权限数据核验失败，未发送；请检查配置与连接"


def recipient_ids(db, purchase_ids):
    owners = {uid for (uid,) in db.query(Task.owner_user_id).filter(Task.closed_at.is_(None), Task.sid.in_(pilot_sids())).distinct() if uid}
    return sorted(owners | set(purchase_ids))


def build_preview(db, body, now):
    client = verified_client()  
    del client
    portal_url()
    items, blocked = [], []
    for uid in recipient_ids(db, body.purchaseUserIds):
        try:
            user, scope, _ = checked_user(db, uid)
            draft = draft_for(db, user, scope, body.purchaseUserIds, now)
            if draft:
                items.append({"recipientId": uid, "recipient": user.full_name or user.username, **draft})
        except Exception as exc:
            blocked.append({"recipientId": uid, "reason": safe_error(exc)})
    purchase_tasks = {t.id for t, s in task_rows(db, TrackScope(True, 0), now)
                      if t.sid in pilot_sids() and block_keys(s) & PURCHASE_BLOCKS}
    covered = {tid for item in items if item["recipientId"] in body.purchaseUserIds for tid in item["taskIds"]}
    missing_purchase = bool(purchase_tasks - covered)
    return {"items": items, "blocked": blocked, "missingPurchaseRecipient": missing_purchase,
            "previewToken": settings_token(body), "botName": EXPECTED_BOT_NAME,
            "fresh": bool((run := latest_run(db)) and run.snapshot_date == now.date())}


@router.get("/settings")
def get_settings(user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    out = settings_out(db.get(Settings, 1))
    out["canManage"] = is_admin(user)
    if is_admin(user):
        out["users"] = [{"id": u.id, "name": u.full_name or u.username} for u in db.query(User).filter(User.is_active.is_(True)).order_by(User.id)]
    else:
        out.pop("purchaseUserIds")
    return out


@router.post("/preview")
def preview(body: SettingsInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    admin(user)
    require_ready(db)
    try:
        return build_preview(db, body, now_cn())
    except Exception as exc:
        raise HTTPException(503, safe_error(exc)) from None


@router.put("/settings")
def save_settings(body: SettingsInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    admin(user)
    require_ready(db)
    if body.enabled:
        try:
            if not body.confirmed or body.previewToken != settings_token(body):
                raise HTTPException(409, "请先预览收件人和完整提醒，再确认开启")
            checked = build_preview(db, body, now_cn())
            if not checked["fresh"] or checked["blocked"] or checked["missingPurchaseRecipient"]:
                raise HTTPException(409, "当天数据、收件人权限或采购提醒人尚未核验通过，请重新预览")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, safe_error(exc)) from None
    row = db.query(Settings).filter_by(id=1).with_for_update().one()
    if row.version != body.version:
        raise HTTPException(409, "提醒设置已被更新，请重新加载")
    row.enabled, row.purchase_user_ids = body.enabled, sorted(set(body.purchaseUserIds))
    row.version += 1
    row.updated_by, row.updated_at = user.id, now_cn()
    db.commit()
    return settings_out(row)


@router.get("/records")
def records(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    
    scope = resolve_scope(user, db)
    visible = {i for (i,) in scope.query(db.query(Task.id))}
    query = db.query(Delivery)
    if not is_admin(user):
        query = query.filter(Delivery.recipient_id == user.id)
    total = query.count()
    items = []
    now = now_cn()
    for row in query.order_by(Delivery.id.desc()).offset((page - 1) * size).limit(size):
        allowed = is_admin(user) or set(row.payload.get("taskIds", [])) <= visible
        status, diagnostic = row.status, row.diagnostic
        if status == "sending" and row.claimed_at and row.claimed_at < now - timedelta(minutes=10):
            status, diagnostic = "unknown", "进程未保存可靠回执，请核对收件情况；不会自动重发"
        label = STATE_LABELS[status]
        if row.reminder_date < now.date() and status in ("pending", "retry"):
            label = "已过当日窗口，不再重试"
        items.append({"id": row.id, "date": str(row.reminder_date), "recipient": row.recipient_name,
                      "status": status, "statusLabel": label, "attempts": row.attempts,
                      "sentAt": row.sent_at.isoformat() if row.sent_at else None, "diagnostic": diagnostic,
                      "content": row.payload.get("content", "") if allowed else "当前权限范围已变化，原提醒内容不再展示"})
    return {"items": items, "total": total}


def run_delivery(db, delivery_id, purchase_ids, now):
    settings = db.query(Settings).filter_by(id=1).populate_existing().with_for_update().one()
    row = db.query(Delivery).filter_by(id=delivery_id).populate_existing().with_for_update().one()
    if row.status not in ("pending", "retry", "skipped") or row.attempts >= MAX_ATTEMPTS or (row.next_attempt_at and row.next_attempt_at > now):
        db.rollback()
        return
    
    if not settings or not settings.enabled or settings.purchase_user_ids != purchase_ids:
        db.rollback()
        return
    try:
        user, scope, uid = checked_user(db, row.recipient_id)
        draft = draft_for(db, user, scope, purchase_ids, now)
        if draft is None:
            row.status, row.diagnostic = "skipped", "当前没有待提醒任务；当日窗口内出现待办将再次检查"
            row.next_attempt_at = None
            db.commit()
            return
        client = verified_client()
        row.payload, row.recipient_name = draft, user.full_name or user.username
    except Exception as exc:
        row.attempts += 1
        row.status = "retry" if row.attempts < MAX_ATTEMPTS else "failed"
        row.next_attempt_at = now + timedelta(minutes=15 * row.attempts)
        row.diagnostic = safe_error(exc)
        db.commit()
        return
    row.attempts += 1
    row.status, row.claimed_at, row.diagnostic = "sending", now, None
    db.commit()  
    try:
        response = send_card(uid, draft["card"], receive_id_type="user_id", client=client)
    except Exception:
        response = {"ok": False, "code": -1}
    if response.get("ok") and response.get("message_id"):
        row.status, row.message_id, row.sent_at = "sent", response["message_id"], now_cn()
    elif isinstance(response.get("code"), int) and response["code"] > 0:
        row.status = "retry" if row.attempts < MAX_ATTEMPTS else "failed"
        row.next_attempt_at = now + timedelta(minutes=15 * row.attempts)
        row.diagnostic = f"飞书明确拒绝发送（代码{response['code']}）；仅重试未发送的请求"
    else:
        row.status, row.diagnostic = "unknown", "未取得可靠发送回执，请核对收件情况；不会自动重发"
    db.commit()


def run_scheduled_job():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "scheduler_role_required"}
    now = now_cn()
    if not time(10) <= now.time() <= time(18):
        return {"skipped": "outside_window"}
    import database
    with database.SessionLocal() as db:
        require_ready(db)
        settings = db.query(Settings).filter_by(id=1).with_for_update().one()
        if not settings.enabled:
            return {"skipped": "disabled"}
        if not is_workday(now.date(), load_overrides(db, now.date())):
            return {"skipped": "non_workday"}
        run = latest_run(db)
        if not run or run.snapshot_date != now.date():
            return {"skipped": "today_data_not_ready"}
        purchases = list(settings.purchase_user_ids)
        existing = {r.recipient_id: r for r in db.query(Delivery).filter_by(reminder_date=now.date())}
        for uid in recipient_ids(db, purchases):
            if uid not in existing:
                user = db.get(User, uid)
                row = Delivery(reminder_date=now.date(), recipient_id=uid,
                    recipient_name=(user.full_name or user.username) if user else "账号待核实",
                    status="pending", payload={}, attempts=0, created_at=now)
                db.add(row)
        db.query(Delivery).filter(Delivery.status == "sending", Delivery.claimed_at < now - timedelta(minutes=10)).update(
            {"status": "unknown", "diagnostic": "进程未保存可靠回执，请核对收件情况；不会自动重发"})
        db.commit()
        ids = [i for (i,) in db.query(Delivery.id).filter(Delivery.reminder_date == now.date(), Delivery.status.in_(("pending", "retry", "skipped")))]
        for delivery_id in ids:
            try:
                run_delivery(db, delivery_id, purchases, now)
            except Exception as exc:
                db.rollback()
                log.error("restock_reminder.delivery_failed id=%s error_type=%s", delivery_id, type(exc).__name__)
        return {"checked": len(ids)}


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_PUHUO_SUPPLY_REMINDERS, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_PUHUO_SUPPLY_REMINDERS),
                             run_scheduled_job, startup=False, quiet=quiet)
