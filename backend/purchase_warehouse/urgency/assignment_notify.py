"""加急安排仅通知当前负责人；网络调用在业务提交及释放连接之后。"""
import json
import logging
from datetime import datetime

from fastapi import HTTPException

from config import config
from purchase_warehouse.qc.urgent_notify import _plain

logger = logging.getLogger(__name__)


def create_message(db, assignment, source, operator):
    from messages.models import Message

    assignment.notification_id = None
    if assignment.assignee_id is None:
        assignment.notification_state = "not_assigned"
        return None
    if assignment.assignee_id == operator.id:
        assignment.notification_state = "self"
        return None
    try:
        with db.begin_nested():
            lines = [f"- 加急：{_plain(source['label'])}（{_plain(source['scope'])}）",
                     f"- 原因：{_plain(source['reason']) or '未填写'}",
                     f"- 负责人：{_plain(assignment.assignee_name)}，请打开后确认接手。",
                     f"- 安排人：{_plain(assignment.assigned_by_name)}",
                     "- 接手只表示负责跟进；取件、开工按现场实际操作记录。"]
            base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
            if base:
                lines.append(f"- [查看当前分工并接手]({base}/#/warehouse-qc/workbench?urgency_kind={source['kind']}&urgency_id={source['id']})")
            msg = Message(title=f"加急待接手：{source['label']}"[:200], content="\n".join(lines),
                          recipient_type="user", recipient_ids=[assignment.assignee_id],
                          popup=False, push_feishu=True, is_active=True, sender_id=operator.id)
            db.add(msg)
            db.flush()
        assignment.notification_id = msg.id
        assignment.notification_state = "queued"
        return msg.id
    except Exception:
        assignment.notification_state = "failed"
        logger.exception("urgency.assignment.notification.create_failed source=%s:%s", source["kind"], source["id"])
        return None


def deliver(message_id, assignment_id):
    import database
    import lark_oapi as lark
    from feishu.ops_client import EXPECTED_BOT_NAME, get_ops_client
    from feishu.service import send_post
    from feishu.user_map import get_feishu_uid
    from messages.models import Message
    from messages.router import _build_feishu_post
    from .assignment_models import WarehouseUrgencyAssignment as Assignment
    from .assignment_service import eligible_user, source_context

    if database.SessionLocal is None:
        return
    
    try:
        with database.SessionLocal() as db:
            row = db.get(Assignment, assignment_id, with_for_update=True)
            if row is None or row.notification_id != message_id or row.notification_state != "queued":
                return
            msg = db.get(Message, message_id)
            source = source_context(db, row.source_kind, row.source_id)
            if not source["active"] or row.accepted_at or msg is None or not msg.is_active:
                row.notification_state = "obsolete"
                db.commit()
                return
            try:
                owner = eligible_user(db, row.assignee_id)
            except HTTPException:
                row.notification_state = "unavailable"
                db.commit()
                return
            username, payload = owner.username, _build_feishu_post(msg)
            row.notification_state = "sending"
            db.commit()
    except Exception:
        logger.exception("urgency.assignment.notification.claim_failed message_id=%s", message_id)
        return

    state, attempted = "failed", False
    try:
        uid = get_feishu_uid(username or "")
        if not uid:
            state = "unbound"
        else:
            client = get_ops_client()
            request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
                       .uri("/open-apis/bot/v3/info").token_types({lark.AccessTokenType.TENANT}).build())
            response = client.request(request)
            info = json.loads(response.raw.content)
            if info.get("code") != 0 or (info.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
                raise ValueError("OPS 机器人身份核验失败")
            attempted = True
            result = send_post(uid, payload, receive_id_type="user_id", client=client)
            state = "sent" if result.get("ok") else "failed"
    except Exception:
        state = "unknown" if attempted else "failed"
        logger.exception("urgency.assignment.notification.delivery_failed message_id=%s", message_id)
    try:
        with database.SessionLocal() as db:
            row = db.get(Assignment, assignment_id, with_for_update=True)
            if row is not None and row.notification_id == message_id:
                row.notification_state = state
            if state == "sent":
                msg = db.get(Message, message_id)
                if msg is not None:
                    msg.feishu_pushed_at = datetime.now()
            db.commit()
    except Exception:
        logger.exception("urgency.assignment.notification.result_unknown message_id=%s", message_id)
