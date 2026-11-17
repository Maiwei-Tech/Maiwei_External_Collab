"""Monday opening shortfalls: freeze each group notice before one external send."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
import json
import logging
import os
import uuid
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import text, update

from ops_opening.models import OpeningWeeklyNotice as Notice
from ops_opening.weekly_delivery import DeliveryError, OpeningSender
from ops_opening.weekly_report import build_reports, resolve_recipient, validate_report_route

log = logging.getLogger(__name__)
ZONE = ZoneInfo("Asia/Shanghai")
LOCK_KEY = 71261021
TERMINAL = {"sent", "unknown", "rejected", "verify_pending"}


def local_now():
    return datetime.now(ZONE)


def previous_week(now):
    local = now.astimezone(ZONE)
    return local.date() - timedelta(days=local.weekday() + 7)


def in_window(now):
    local = now.astimezone(ZONE)
    return local.weekday() == 0 and 570 <= local.hour * 60 + local.minute <= 630


def card(report):
    rows = report["rows"]
    lines = [f'{r["employee_name"]}：周目标 {r["target"]} 个，已完成 {r["completed"]} 个，还差 {r["shortfall"]} 个。'
             for r in rows]
    elements = [
        {"tag": "div", "text": {"tag": "plain_text", "content":
            f'统计周期：{report["week_start"]} 至 {report["week_end"]}\n运营组：{report["department_name"]}'}},
        {"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}},
        {"tag": "div", "text": {"tag": "plain_text", "content":
            f'未完成 {len(rows)} 人，合计还差 {sum(r["shortfall"] for r in rows)} 个。请跟进以上运营。'}},
    ]
    if report.get("unknown"):
        elements.append({"tag": "div", "text": {"tag": "plain_text", "content":
            "以下人员数据待核实，未计入上述差额：\n" + "\n".join(
                f'{r["employee_name"]}：{r["reason"]}' for r in report["unknown"])}})
    elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content":
        f'截至 {report.get("queried_at") or "本次查询"}。周目标含本周逾期补开；已完成按开品任务源 SKU 口径，'
        '补传按已填选品时间归日。此消息供任务跟进，非审核或绩效结论。'}]})
    result = {"config": {"wide_screen_mode": True}, "header": {
        "title": {"tag": "plain_text", "content": "上周开品任务未完成提醒"}, "template": "orange"},
        "elements": elements}
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 28000:
        raise ValueError("本组通知内容超过单条安全长度，未发送")
    return result


@contextmanager
def notification_lock(engine):
    
    dialect = engine.dialect.name
    if dialect not in {"postgresql", "mysql"}:
        raise RuntimeError("周提醒需要支持跨进程锁的主库")
    acquire = "SELECT pg_try_advisory_lock(:key)" if dialect == "postgresql" else "SELECT GET_LOCK(:key, 0)"
    release = "SELECT pg_advisory_unlock(:key)" if dialect == "postgresql" else "SELECT RELEASE_LOCK(:key)"
    key = LOCK_KEY if dialect == "postgresql" else f"ops-opening-weekly-{LOCK_KEY}"
    with engine.connect() as conn:
        acquired = bool(conn.execute(text(acquire), {"key": key}).scalar())
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text(release), {"key": key})
                conn.commit()


def prepare(db, week_start, reports, now):
    """Called under the job lock. Sent/uncertain snapshots are never replaced."""
    existing = db.query(Notice).filter(Notice.week_start == week_start).all()
    by_key = {(row.department_id, row.leader_id): row for row in existing}
    active_keys = {(r["department_id"], r["leader_id"]) for r in reports}
    for row in existing:
        if row.status == "sending":
            row.status, row.message = "unknown", "上次发送中断，结果待核实；禁止自动重发"
        elif (row.department_id, row.leader_id) not in active_keys and row.status not in TERMINAL:
            row.status, row.message = "suppressed", "本次无对应缺口或接收范围已变化，未发送"
    for report in reports:
        key = (report["department_id"], report["leader_id"])
        row = by_key.get(key)
        if row is not None and row.status in TERMINAL:
            continue
        if row is None:
            row = Notice(week_start=week_start, department_id=key[0], leader_id=key[1],
                created_at=now, request_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL,
                    f"portal:ops-opening-shortfall:{week_start}:{key[0]}:{key[1]}")), attempts=0)
            db.add(row)
        row.snapshot, row.card = deepcopy(report), card(report)
        row.status, row.message, row.recipient_uid = "pending", "待发送", None
        try:
            validate_report_route(db, report)
            row.recipient_uid = resolve_recipient(db, row.leader_id)
        except ValueError as exc:
            row.status, row.message = "blocked", str(exc)[:300]
    db.commit()


def deliver_one(db, row, sender, now):
    """The sending commit must succeed before POST; uncertainty is never retried."""
    if row.status == "verify_pending" and row.message_id:
        if sender.verify(row.message_id):
            row.status, row.message, row.sent_at = "sent", "已发送并回读确认", now
            db.commit()
        return
    if row.status != "pending":
        return
    try:
        validate_report_route(db, row.snapshot)
        if resolve_recipient(db, row.leader_id) != row.recipient_uid:
            raise ValueError("收件人映射已变化，未发送")
    except ValueError as exc:
        row.status, row.message = "blocked", str(exc)[:300]
        db.commit()
        return
    claimed = db.execute(update(Notice).where(Notice.id == row.id, Notice.status == "pending").values(
        status="sending", attempts=Notice.attempts + 1, attempted_at=now, message="正在发送"))
    if claimed.rowcount != 1:
        db.rollback()
        return
    db.commit()
    try:
        message_id = sender.send(row.recipient_uid, row.card, row.request_uuid)
    except DeliveryError as exc:
        row.status = "unknown" if exc.unknown else "pending" if exc.retry else "rejected"
        row.message = str(exc)[:300]
        db.commit()
        return
    except Exception:
        row.status, row.message = "unknown", "发送结果待核实，禁止自动重发"
        db.commit()
        return
    row.message_id, row.status = message_id, "verify_pending"
    row.message = "已取得消息编号，等待回读；不重复发送"
    db.commit()  
    if sender.verify(message_id):
        row.status, row.message, row.sent_at = "sent", "已发送并回读确认", now
        db.commit()


def summary(db, week_start, problems=()):
    rows = db.query(Notice).filter(Notice.week_start == week_start).all()
    result = {"sent": sum(r.status == "sent" for r in rows),
              "pending": sum(r.status in {"pending", "verify_pending"} for r in rows),
              "unknown": sum(r.status in {"sending", "unknown"} for r in rows),
              "blocked": sum(r.status in {"blocked", "rejected"} for r in rows),
              "problems": list(problems), "week_start": week_start.isoformat()}
    issue_count = result["pending"] + result["unknown"] + result["blocked"] + len(problems)
    result["status"] = ("partial" if result["sent"] else "failed") if issue_count else "success"
    result["summary"] = (f'上周开品提醒：已确认发送 {result["sent"]} 份，待处理 '
                         f'{result["pending"] + result["unknown"] + result["blocked"]} 份，核对问题 {len(problems)} 项')
    return result


def run_batch(db, sender, now):
    """One Monday run; caller holds notification_lock for its full lifetime."""
    week_start = previous_week(now)
    report = build_reports(db, week_start)
    stamp = now.astimezone(ZONE).replace(tzinfo=None)
    prepare(db, week_start, report["reports"], stamp)
    pending = db.query(Notice).filter(Notice.week_start == week_start,
        Notice.status.in_(("pending", "verify_pending"))).order_by(Notice.id).all()
    if pending:
        try:
            sender.identify()
        except Exception:
            log.warning("opening.weekly_identity_unavailable")
            return summary(db, week_start, [*report["problems"], "OPS 机器人身份暂不可核实，未发送"])
    for row in pending:
        deliver_one(db, row, sender, stamp)
    return summary(db, week_start, report["problems"])


def run_weekly_shortfall_job():
    
    now = local_now()
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip().lower() != "scheduler" or not in_window(now):
        return {"status": "skipped", "summary": "仅独立调度进程在周一 09:30 后一小时内执行"}
    import database
    try:
        with notification_lock(database.engine) as acquired:
            if not acquired:
                return {"status": "skipped", "summary": "已有周提醒任务执行中"}
            with database.SessionLocal(expire_on_commit=False) as db, httpx.Client(timeout=8) as http:
                return run_batch(db, OpeningSender(http), now)
    except Exception as exc:
        log.error("opening.weekly_failed error_type=%s", type(exc).__name__)
        return {"status": "failed", "summary": "周提醒执行未完成，请核对通知记录；不重发未知结果"}
