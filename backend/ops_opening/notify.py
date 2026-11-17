"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
import time
from urllib.parse import urlsplit

from auth.models import User
from auth.users import _normalize_phone
from config import config
from feishu.client import FeishuNotConfigured, _build_client
from feishu.service import send_card
from feishu.user_map import get_feishu_uid
from ops_opening.models import OpeningPlan as Plan, OpeningPlanNotice as Notice

logger = logging.getLogger(__name__)


DELIVER_BUDGET_SECONDS = 20
FEISHU_HTTP_TIMEOUT_SECONDS = 8
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def plan_url():
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.hostname not in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
                 and not parsed.username and not parsed.password
                 and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    return f"{base}/#/ops-opening/index" if base else None


def card(employee_name, plan, rows, url):
    """一个人的本周开品任务书。**没有按钮**（除了跳转链接），不需要卡片回调。"""
    total = sum(row.target_count or 0 for row in rows)
    lines = []
    for row in rows:
        day = WEEKDAYS[row.work_date.weekday()]
        target = f"{row.target_count} 个" if row.target_count is not None else "未定数量"
        note = f"　{row.note}" if row.note else ""
        lines.append(f"{row.work_date:%m-%d}（{day}）　{target}{note}")
    elements = [
        {"tag": "div", "text": {"tag": "plain_text",
                                "content": f"{employee_name}，本周（{plan.week_start:%m-%d} 起）你的开品任务："}},
        {"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines) or "本周没有排期"}},
        {"tag": "div", "text": {"tag": "plain_text", "content": f"合计 {total} 个"}},
    ]
    if plan.reason:
        elements.append({"tag": "div", "text": {"tag": "plain_text", "content": f"说明：{plan.reason}"}})
    if url:
        elements.append({"tag": "action", "actions": [
            {"tag": "button", "text": {"tag": "plain_text", "content": "打开开品任务"},
             "url": url, "type": "primary"}]})
    return {"config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": f"本周开品任务 · {plan.title}"},
                       "template": "blue"},
            "elements": elements}


def prepare(db, plan, items, created_at):
    """在发布事务里记下「要通知谁」。一人一行，不重复建。"""
    existing = {row.employee_id for row in
                db.query(Notice.employee_id).filter(Notice.plan_id == plan.id)}
    names = {}
    for item in items:
        names.setdefault(item.employee_id, item.employee_name)
    for employee_id, name in names.items():
        if employee_id in existing:
            continue
        db.add(Notice(plan_id=plan.id, employee_id=employee_id, employee_name=name,
                      status="pending", message="待发送", created_at=created_at))


def summary(db, plan_id):
    """页面上「已通知 27/29」用。没有通知行就返回 None —— 旧计划本来就没有。"""
    rows = db.query(Notice).filter(Notice.plan_id == plan_id).all()
    if not rows:
        return None
    return {"total": len(rows),
            "sent": sum(1 for row in rows if row.status == "sent"),
            "pending": sum(1 for row in rows if row.status == "pending"),
            "problems": [{"employee_name": row.employee_name, "status": row.status,
                          "message": row.message}
                         for row in rows if row.status in {"failed", "no_account"}]}


def deliver(db, plan, items, budget_seconds=DELIVER_BUDGET_SECONDS):
    """逐张发 pending 通知，调度预算耗尽后不再开始下一张。**整段 fail-soft。**

    ★ 只发已存在的 pending，绝不补建通知行 —— 见模块头注释。
    """
    plan_id = plan.id
    pending = (db.query(Notice.id, Notice.employee_id)
               .filter(Notice.plan_id == plan.id, Notice.status.in_(("pending", "failed")))
               .order_by(Notice.id).all())
    if not pending:
        return summary(db, plan_id)
    by_employee = {}
    for item in items:
        by_employee.setdefault(item.employee_id, []).append(item)
    url = plan_url()
    deadline = time.monotonic() + budget_seconds
    client = None
    now_value = None
    try:
        from ops_opening.service import now as service_now
        now_value = service_now()
    except Exception:  # noqa: BLE001 取不到时间不该让通知整体失败
        pass
    for notice_id, employee_id in pending:
        if time.monotonic() >= deadline:
            break                                   
        
        uid, lookup_error = None, None
        try:
            person = db.get(User, employee_id)
            uid = get_feishu_uid(_normalize_phone(person.phone or person.username)) if person else None
        except Exception as exc:
            lookup_error = type(exc).__name__
        
        
        notice = (db.query(Notice).filter(Notice.id == notice_id,
                                         Notice.status.in_(("pending", "failed")))
                  .populate_existing().with_for_update(skip_locked=True).one_or_none())
        if notice is None:
            db.rollback()
            continue
        current_plan = (db.query(Plan).filter(Plan.id == plan_id)
                        .populate_existing().one_or_none())
        if current_plan is None or current_plan.state != "published":
            db.rollback()
            break
        status, message = "failed", "发送失败"
        try:
            if lookup_error:
                message = "飞书账号查询失败，请重试"
                logger.warning("ops_opening.notice_account_failed plan=%s employee=%s error_type=%s",
                               plan_id, notice.employee_id, lookup_error)
            elif not uid:
                status, message = "no_account", "未匹配飞书账号，请核对员工手机号"
            else:
                if client is None:
                    client = _build_client(timeout=FEISHU_HTTP_TIMEOUT_SECONDS)
                rows = sorted(by_employee.get(notice.employee_id, []), key=lambda r: r.work_date)
                response = send_card(uid, card(notice.employee_name, current_plan, rows, url),
                                     receive_id_type="user_id", client=client)
                if response.get("ok") and response.get("message_id"):
                    status, message = "sent", "已发送"
                else:
                    status, message = "failed", "飞书发送结果未确认"
        except FeishuNotConfigured:
            status, message = "failed", "飞书应用未配置，未发送"
        except Exception as exc:  # noqa: BLE001 单个人失败不该中断整批
            logger.warning("ops_opening.notice_failed plan=%s employee=%s error_type=%s",
                           plan_id, notice.employee_id, type(exc).__name__)
        notice.status, notice.message = status, message
        notice.attempted_at = now_value
        try:
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            logger.error("ops_opening.notice_audit_failed plan=%s", plan_id)
            break
    return summary(db, plan_id)
