"""旧固定名单通知的兼容实现；现役人工加急入口使用 assignment_notify 定向分工。"""
import json
import logging
from datetime import datetime
from urllib.parse import quote

from config import config
from purchase_warehouse.qc.urgent_notify import _plain, _recipient_ids

logger = logging.getLogger(__name__)


def create_message(db, flag, user):
    from messages.models import Message

    recipients = _recipient_ids(db, exclude_id=user.id)
    if not recipients:
        return None
    scope = "整单" if flag.whole_order else "、".join(t["sku"] for t in flag.targets)
    lines = [
        f"- 采购单：{_plain(flag.order_sn)}",
        f"- 加急范围：{_plain(scope)}",
        f"- 原因：{_plain(flag.reason)}",
        f"- 标记人：{_plain(flag.marked_by_name)}",
        "- 所选范围全部入库后自动结束；部分入库继续加急。",
    ]
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"- [打开全流程追溯]({base}/#/warehouse-admin/trace?po={quote(flag.order_sn)})")
    msg = Message(
        title=f"采购加急：{flag.order_sn}", content="\n".join(lines),
        recipient_type="user", recipient_ids=recipients, popup=False,
        push_feishu=True, is_active=True, sender_id=user.id)
    db.add(msg)
    db.flush()
    flag.notification_id = msg.id
    return msg


def push_ops_message(message_id):
    import database
    import lark_oapi as lark
    from auth.models import User
    from feishu.ops_client import EXPECTED_BOT_NAME, get_ops_client
    from feishu.service import send_post
    from feishu.user_map import get_feishu_uid
    from messages.models import Message
    from messages.router import _build_feishu_post

    if database.SessionLocal is None:
        return
    with database.SessionLocal() as db:
        try:
            msg = db.query(Message).filter_by(id=message_id).with_for_update().one_or_none()
            if msg is None or not msg.is_active or msg.feishu_pushed_at:
                return
            client = get_ops_client()
            request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
                       .uri("/open-apis/bot/v3/info")
                       .token_types({lark.AccessTokenType.TENANT}).build())
            response = client.request(request)
            info = json.loads(response.raw.content)
            if (info.get("code") != 0
                    or (info.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME):
                raise ValueError("OPS 机器人身份核验失败")
            users = db.query(User.username).filter(
                User.id.in_(msg.recipient_ids or []), User.is_active.is_(True)).all()
            targets = sorted({uid for u in users
                              if (uid := get_feishu_uid(u.username or ""))})
            if not targets:
                return
            payload = _build_feishu_post(msg)
            succeeded = True
            for uid in targets:
                result = send_post(uid, payload, receive_id_type="user_id", client=client)
                if not result.get("ok"):
                    succeeded = False
                    logger.warning("po_urgency.feishu.failed message_id=%s", message_id)
            if succeeded:
                msg.feishu_pushed_at = datetime.now()
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("po_urgency.feishu.failed message_id=%s", message_id)
