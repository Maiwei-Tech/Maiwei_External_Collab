"""仅scheduler投递已经提交的加急进度。认领和结果短事务，HTTP不占门户连接。"""
from datetime import datetime, timedelta
import json
import logging
import os

from .progress_models import WarehouseUrgencyProgressNotice as Notice

logger = logging.getLogger(__name__)


def card(notice):
    from config import config
    data = notice.snapshot_json
    fields = [("采购／本箱", data.get("source_label")), ("加急范围", data.get("source_scope")),
              ("本批", data.get("batch")), ("数量", data.get("quantity")), ("该节点位置", data.get("location")),
              ("节点结果", data.get("result")), ("跟进人", data.get("owner") or "待安排"),
              ("下一步", data.get("next")), ("记录时间", notice.happened_at.strftime("%Y-%m-%d %H:%M")),
              ("收件人", notice.recipient_name + "（原加急设置人）")]
    elements = [{"tag": "div", "text": {"tag": "plain_text", "content": f"{label}：{value or '未记录'}"[:1600]}}
                for label, value in fields]
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base.startswith("https://") or base.startswith("http://"):
        elements.append({"tag": "action", "actions": [{"tag": "button", "type": "primary",
            "text": {"tag": "plain_text", "content": "查看当前分工与本批进度"},
            "url": f"{base}/purchase-warehouse-app/urgency-work.html?kind={notice.source_kind}&id={notice.source_id}"}]})
    elements.append({"tag": "note", "elements": [{"tag": "plain_text",
        "content": "以上为该节点发生时的记录，最新状态请打开原记录核对。"}]})
    return {"config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": data.get("title", "加急进度")}, "template": "blue"},
            "elements": elements}


def _send(username, payload, request_id):
    import lark_oapi as lark
    from feishu.ops_client import EXPECTED_BOT_NAME, get_ops_client
    from feishu.service import send_card
    from feishu.user_map import get_feishu_uid
    attempted = False
    try:
        uid = get_feishu_uid(username)
        if not uid:
            return "unbound", None, "原设置人未绑定飞书，请联系本人。"
        client = get_ops_client()
        req = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET).uri("/open-apis/bot/v3/info")
               .token_types({lark.AccessTokenType.TENANT}).build())
        info = json.loads(client.request(req).raw.content)
        if info.get("code") != 0 or (info.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
            return "failed", None, "OPS机器人身份核验失败，未发送。"
        attempted = True
        result = send_card(uid, payload, receive_id_type="user_id", client=client, message_uuid=request_id)
        if result.get("ok") and result.get("message_id"):
            return "sent", result["message_id"], "已发送给原加急设置人。"
        if result.get("code") not in (None, -1, 0):
            return "failed", None, "飞书明确拒绝本次发送，可核对后补发。"
        return "unknown", None, "发送结果未知，请先核对设置人是否收到。"
    except Exception:
        logger.exception("urgency.progress.transport_failed attempted=%s", attempted)
        return ("unknown" if attempted else "failed"), None, "发送结果待核。" if attempted else "通知准备失败，请核对绑定和机器人配置。"


def deliver(notice_id, *, session_factory=None, transport=None):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "not_scheduler_process"}
    if session_factory is None:
        from database import SessionLocal
        session_factory = SessionLocal
    if session_factory is None:
        return {"skipped": "no_session"}
    from auth.models import User
    from purchase_warehouse.receiving.models import WarehousePackage
    from sqlalchemy import or_
    from .assignment_service import _users_with_menu
    from .progress_service import _flag
    try:
        with session_factory() as db:
            row = db.get(Notice, notice_id, with_for_update=True, populate_existing=True)
            if row is None or row.state != "queued":
                return {"skipped": "already_claimed"}
            flag = _flag(db, row.source_kind, row.source_id)
            if flag is None or flag.cancelled_at or flag.marked_by != row.recipient_id:
                row.state, row.result_hint = "obsolete", "原加急已取消或来源已失效，本次不发送。"
                db.commit()
                return {"skipped": "cancelled"}
            if row.entity_kind == "package":
                package = db.get(WarehousePackage, row.entity_id)
                if package is None or package.registration_cancelled_at:
                    row.state, row.result_hint = "obsolete", "本箱收货登记已撤销，本次不发送。"
                    db.commit()
                    return {"skipped": "registration_cancelled"}
            allowed = or_(User.id.in_(_users_with_menu(db, "warehouse_qc").with_entities(User.id).statement),
                          User.id.in_(_users_with_menu(db, "warehouse_admin").with_entities(User.id).statement))
            owner = db.query(User).filter(User.id == row.recipient_id, User.is_active.is_(True), allowed).one_or_none()
            if owner is None:
                row.state, row.result_hint = "unavailable", "原设置人已停用或无原查看权限，请管理人员核对。"
                db.commit()
                return {"skipped": "unavailable"}
            username, payload, request_id, version = owner.username, card(row), row.delivery_uuid, row.version
            row.state, row.claimed_at, row.result_hint = "sending", datetime.now(), "发送结果待确认。"
            db.commit()
    except Exception:
        logger.exception("urgency.progress.claim_failed notice=%s", notice_id)
        return {"failed": "claim"}
    
    try:
        state, message_id, hint = (transport or _send)(username, payload, request_id)
    except Exception:
        state, message_id, hint = "unknown", None, "发送结果未知，请先核对设置人是否收到。"
        logger.exception("urgency.progress.send_unknown notice=%s", notice_id)
    try:
        with session_factory() as db:
            row = db.get(Notice, notice_id, with_for_update=True)
            if row is not None and row.version == version and row.state == "sending":
                row.state, row.message_id, row.result_hint = state, message_id, hint
                row.delivered_at = datetime.now() if state == "sent" else None
            db.commit()
    except Exception:
        logger.exception("urgency.progress.result_unknown notice=%s", notice_id)
    return {"state": state}


def tick(*, session_factory=None, transport=None):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "not_scheduler_process"}
    if session_factory is None:
        from database import SessionLocal
        session_factory = SessionLocal
    if session_factory is None:
        return {"skipped": "no_session"}
    with session_factory() as db:
        
        db.query(Notice).filter(Notice.state == "sending", Notice.claimed_at < datetime.now() - timedelta(minutes=5)).update(
            {Notice.state: "unknown", Notice.result_hint: "发送进程未取得最终回执，请先核对设置人是否收到。"}, synchronize_session=False)
        ids = [r[0] for r in db.query(Notice.id).filter_by(state="queued").order_by(Notice.id).limit(20)]
        db.commit()
    for notice_id in ids:
        deliver(notice_id, session_factory=session_factory, transport=transport)
    return {"checked": len(ids)}


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_PW_URGENCY_PROGRESS, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_PW_URGENCY_PROGRESS), tick,
                             startup=False, quiet=quiet)
