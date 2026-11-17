"""Persist one coordinator notice per confirmed selection before sending Feishu."""
import logging
from datetime import datetime

from auth.models import User
from auth.users import _normalize_phone
from feishu.client import FeishuNotConfigured
from feishu.service import send_card
from feishu.user_map import get_feishu_uid
from supply_chain import access as acl
from supply_chain.models import Event, Task
from supply_chain.notifications import EXPECTED_BOT_NAME, buyer_url, verified_client

logger = logging.getLogger(__name__)
ACTION = "import_notification"
RETRYABLE = {"pending", "not_sent"}


def prepare(db, batch, tasks, actor, coordinator):
    tasks = [task for task in tasks if task.workflow_version != 3]
    if not tasks:
        return None
    event = Event(task_id=tasks[0].id, action=ACTION, actor_id=actor.id,
                  actor_name=actor.full_name or actor.username,
                  note="开发需求已导入，待提醒供应链主管分配",
                  snapshot={"batch_id": batch.id, "filename": batch.filename,
                            "task_ids": [task.id for task in tasks],
                            "recipient_id": coordinator.id,
                            "recipient_name": coordinator.full_name or coordinator.username,
                            "uploaded_at": batch.created_at.isoformat(),
                            "confirmed_at": batch.confirmed_at.isoformat(),
                            "count": len(tasks), "status": "pending",
                            "message": "导入已成功，飞书分配提醒待发送"})
    db.add(event)
    db.flush()
    return event.id


def public(event):
    snapshot = event.snapshot
    return {"id": event.id, "can_retry": snapshot.get("status") in RETRYABLE,
            **{key: snapshot.get(key) for key in
               ("status", "message", "recipient_name", "count", "uploaded_at", "confirmed_at", "sent_at", "message_id")}}


def for_rows(db, rows):
    ids = {r.get("_result", {}).get("notification_event_id") for r in rows} - {None}
    if not ids or db is None:
        return []
    return [public(event) for event in db.query(Event).filter(Event.id.in_(ids), Event.action == ACTION).order_by(Event.id)]


def card(snapshot, actor_name, items, url):
    lines = [f"开发/运营：{actor_name}", f"文件：{snapshot['filename']}",
             f"上传时间：{snapshot['uploaded_at'].replace('T', ' ')[:19]}（北京时间）",
             f"确认导入：{snapshot['confirmed_at'].replace('T', ' ')[:19]}（北京时间）",
             f"本次新增待分配：{len(items)} 个 SKU", "", "请分配寻源人员："]
    lines.extend(f"{task.sku} · {task.product_name}" for task in items[:10])
    if len(items) > 10:
        lines.append(f"另有 {len(items) - 10} 个 SKU，请在供应链工作台查看。")
    return {"schema": "2.0", "header": {"title": {"tag": "plain_text", "content": "开发需求已上传 · 请分配寻源"}, "template": "blue"},
            "body": {"elements": [
                {"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}},
                {"tag": "button", "text": {"tag": "plain_text", "content": "前往供应链分配"},
                 "type": "primary", "behaviors": [{"type": "open_url", "default_url": url}]}]}}


def deliver(db, event_id):
    """Claim commits before I/O; uncertain sends are never automatically repeated."""
    attempted = False
    claimed = False
    try:
        db.rollback()
        event = db.query(Event).filter_by(id=event_id, action=ACTION).populate_existing().with_for_update().one()
        if event.snapshot.get("status") not in RETRYABLE:
            result = public(event)
            db.rollback()
            return result
        snapshot = dict(event.snapshot)
        recipient = db.get(User, snapshot["recipient_id"])
        items = db.query(Task).filter(Task.id.in_(snapshot["task_ids"]),
                                     Task.batch_id == snapshot["batch_id"], Task.status == "pending_assignment",
                                     Task.assignee_id.is_(None), Task.workflow_version != 3,
                                     Task.coordinator_id == snapshot["recipient_id"]).order_by(Task.id).all()
        eligible = bool(recipient and recipient.is_active and recipient.id == acl.coordinator_id()
                        and acl.manager(recipient, db))
        phone = _normalize_phone(recipient.phone or recipient.username) if recipient else ""
        url = buyer_url()
        message_card = card(snapshot, event.actor_name, items, url) if url and items else None
        count = len(items)
        event.snapshot = {**snapshot, "status": "sending", "message": "飞书分配提醒发送中，结果未确认时请勿重发",
                          "attempted_at": datetime.now().isoformat()}
        db.commit()
        claimed = True
        status, message, message_id = "not_sent", "", None
        if not items:
            status, message = "superseded", "本次任务已不在待分配状态，无需再提醒分配"
        elif not eligible:
            message = "供应链主管账号或权限已变化，未发送分配提醒"
        elif not url:
            message = "门户访问地址未配置，未发送分配提醒"
        else:
            client = verified_client()
            uid = get_feishu_uid(phone)
            if not uid:
                message = "供应链主管未匹配飞书账号，未发送分配提醒，请核对手机号"
            else:
                attempted = True
                response = send_card(uid, message_card, receive_id_type="user_id", client=client)
                if response.get("ok") and response.get("message_id"):
                    status, message_id = "sent", response["message_id"]
                    message = f"已通过{EXPECTED_BOT_NAME}提醒 {snapshot['recipient_name']} 分配 {count} 个 SKU"
                else:
                    status, message = "unknown", "飞书发送结果未确认，请核对主管收件消息；不要重复上传或重发"
    except FeishuNotConfigured:
        status, message_id = ("unknown" if attempted else "not_sent"), None
        message = ("飞书发送结果待核对，请勿重复上传或重发" if attempted else
                   "飞书机器人未配置或身份核验未通过，未发送分配提醒")
    except Exception as exc:
        db.rollback()
        status, message_id = ("unknown" if attempted else "not_sent"), None
        message = ("飞书发送结果待核对，请勿重复上传或重发" if attempted else
                   "分配提醒准备失败，导入任务已保留，可重试通知")
        logger.warning("supply_chain.import_notice_failed event_id=%s error_type=%s", event_id, type(exc).__name__)
        if not claimed:
            return {"id": event_id, "status": "unknown", "message": "导入已成功，通知状态待核对，请刷新上传记录", "can_retry": False}
    try:
        event = db.query(Event).filter_by(id=event_id, action=ACTION).populate_existing().with_for_update().one()
        event.snapshot = {**event.snapshot, "status": status, "message": message, "message_id": message_id,
                          "sent_at": datetime.now().isoformat() if status == "sent" else None}
        event.note = message
        db.commit()
        return public(event)
    except Exception:
        db.rollback()
        logger.error("supply_chain.import_notice_audit_failed event_id=%s", event_id)
        return {"id": event_id, "status": "unknown", "message": "导入已成功，通知结果留档失败，请核对飞书消息", "can_retry": False}
