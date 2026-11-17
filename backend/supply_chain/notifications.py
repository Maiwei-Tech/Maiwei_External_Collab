"""Operator review cards: commit the task first and never blindly resend a card."""
import json
import logging
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from auth.models import User
from auth.users import _normalize_phone
from config import config
from feishu.client import FeishuNotConfigured, _build_client
from feishu.service import send_card, upload_image
from feishu.user_map import get_feishu_uid
from supply_chain import access as acl
from supply_chain.models import Asset, Candidate, Event, RegistrationJob, Task
from supply_chain import review_cards

logger = logging.getLogger(__name__)
ACTION = "review_notification"
STALL_ACTION = "registration_stall_notice"


STALL_STATUSES = {"failed", "blocked", "conflict", "verification_required"}

STALL_RETRY_MINUTES = 30
EXPECTED_BOT_NAME = "雅典娜"


def verified_client():
    import lark_oapi as lark
    client = _build_client(timeout=8)
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
               .uri("/open-apis/bot/v3/info").token_types({lark.AccessTokenType.TENANT}).build())
    info = json.loads(client.request(request).raw.content)
    if info.get("code") != 0 or (info.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
        raise FeishuNotConfigured("美工审核机器人实际身份核验未通过，未发送")
    return client


def callback_configured():
    return bool(((config.get("feishu") or {}).get("card_ws") or {}).get("enabled"))


def recipient_open_id(client, uid):
    from lark_oapi.api.contact.v3 import GetUserRequest
    request = GetUserRequest.builder().user_id(uid).user_id_type("user_id").build()
    response = client.contact.v3.user.get(request)
    if response.code != 0:
        raise ValueError("Review recipient lookup failed")
    user = getattr(response.data, "user", None)
    value = getattr(user, "open_id", None)
    if not value:
        raise ValueError("Review recipient identity missing")
    return value


def review_url(task_id):
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.hostname not in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
                 and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    return f"{base}/#/listing/sourcing?task={task_id}&view=review" if valid else None


def task_url(task_id, view="operator"):
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.hostname not in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
                 and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    return f"{base}/#/listing/sourcing?task={task_id}&view={view}" if valid else None


def _stall_due(progress, status):
    """该不该发:同一状态成功发过就不再发;发失败的隔 STALL_RETRY_MINUTES 再试。"""
    mark = (progress or {}).get("stall_notified") or {}
    if mark.get("status") != status:
        return True
    if mark.get("ok"):
        return False
    try:
        last = datetime.fromisoformat(mark.get("at") or "")
    except ValueError:
        return True
    return last < datetime.now() - timedelta(minutes=STALL_RETRY_MINUTES)


def notify_stalled(sessions, job_id):
    """录入卡住时提醒原运营。**发送失败绝不影响录入账本** —— 整个函数吞异常。"""
    try:
        with sessions.begin() as db:
            job = db.query(RegistrationJob).filter_by(id=job_id).with_for_update().one_or_none()
            if job is None or job.status not in STALL_STATUSES or not _stall_due(job.progress, job.status):
                return None
            review = (job.progress or {}).get("reference_review") or {}
            if review.get("status") == "pending" and review.get("reviewer_names"):
                return None  
            task = db.get(Task, job.task_id)
            recipient = db.get(User, task.requester_id) if task else None
            if task is None or recipient is None:
                return None
            snapshot = {"task_id": task.id, "sku": task.sku, "product_name": task.product_name,
                        "status": job.status, "message": job.message,
                        "recipient_id": recipient.id,
                        "recipient_name": recipient.full_name or recipient.username,
                        "phone": _normalize_phone(recipient.phone or recipient.username),
                        "url": task_url(task.id, view="registration")}
            
            job.progress = {**(job.progress or {}),
                            "stall_notified": {"status": job.status, "ok": False,
                                               "at": datetime.now().isoformat()}}
        ok, message = _send_stall_card(snapshot)
        with sessions.begin() as db:
            job = db.query(RegistrationJob).filter_by(id=job_id).with_for_update().one_or_none()
            if job is not None:
                mark = dict((job.progress or {}).get("stall_notified") or {})
                job.progress = {**(job.progress or {}), "stall_notified": {**mark, "ok": ok}}
            db.add(Event(task_id=snapshot["task_id"], action=STALL_ACTION, actor_id=0,
                         actor_name="系统（领星录入）", note=message,
                         snapshot={"job_id": job_id, "status": snapshot["status"], "sent": ok}))
        return {"sent": ok, "message": message}
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("supply_chain.stall_notice_failed job_id=%s error_type=%s", job_id, type(exc).__name__)
        return None


def _send_stall_card(snapshot):
    if not callback_configured():
        return False, "飞书应用未启用，未发送领星录入处理提醒"
    try:
        client = verified_client()
        uid = get_feishu_uid(snapshot["phone"])
        if not uid:
            return False, "原运营未匹配飞书账号，未发送领星录入处理提醒"
        response = send_card(uid, review_cards.stalled(snapshot), receive_id_type="user_id", client=client)
        if response.get("ok") and response.get("message_id"):
            return True, f"已提醒 {snapshot['recipient_name']}：{review_cards.REGISTRATION_NOTICE_TITLES.get(snapshot['status'], '领星录入待处理')}"
        return False, "飞书发送结果未确认，领星录入处理提醒可能未送达"
    except FeishuNotConfigured:
        return False, "飞书应用未配置或身份核验未通过，未发送领星录入处理提醒"
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("supply_chain.stall_card_failed sku=%s error_type=%s", snapshot["sku"], type(exc).__name__)
        return False, "领星录入处理提醒发送失败，请直接在 ERP 查看任务"


def prepare(db, task, actor):
    if task.workflow_version != 2 or task.status != "pending_review":
        return None
    for event in db.query(Event).filter_by(task_id=task.id, action=ACTION).order_by(Event.id.desc()):
        if event.snapshot.get("version") == task.version:
            return event
    recipient_id = acl.reviewer_id(task)
    recipient = db.get(User, recipient_id)
    recipient_name = (recipient.full_name or recipient.username) if recipient else "原需求运营"
    candidate = db.get(Candidate, task.selected_candidate_id) if task.selected_candidate_id else None
    data = candidate.data if candidate else {}
    
    from supply_chain import profit as profit_calc
    estimate = profit_calc.current_estimate(task.requirements, data)
    url = review_url(task.id)
    event = Event(task_id=task.id, action=ACTION, actor_id=actor.id, actor_name=actor.full_name or actor.username,
                  note=f"待发送飞书审核提醒给 {recipient_name}",
                  snapshot={"version": task.version, "recipient_id": recipient_id, "recipient_name": recipient_name,
                            "sku": task.sku, "product_name": task.product_name, "outcome": task.outcome,
                            "reason": task.reason, "candidate_id": task.selected_candidate_id, "candidate": dict(data),
                            "profit": estimate,
                            "status": "pending", "message": "飞书审核提醒待发送", "url": url})
    db.add(event)
    db.flush()
    event.snapshot = {**event.snapshot, "card": review_cards.pending(event.snapshot, event.id)}
    return event


def public(event):
    if not event:
        return None
    return {key: event.snapshot.get(key) for key in ("status", "message", "recipient_name", "message_id")}


def deliver(db, event_id):
    
    db.rollback()
    event = db.query(Event).filter_by(id=event_id, action=ACTION).populate_existing().with_for_update().one()
    if event.snapshot.get("status") != "pending":
        result = public(event)
        db.rollback()
        return result
    task = db.get(Task, event.task_id)
    recipient = db.get(User, event.snapshot["recipient_id"])
    eligible = bool(task and task.workflow_version == 2 and task.status == "pending_review"
                    and task.version == event.snapshot["version"] and recipient
                    and acl.can_review(task, recipient, db))
    phone = _normalize_phone(recipient.phone or recipient.username) if recipient else ""
    snapshot = dict(event.snapshot)
    photo_ids = (snapshot.get("candidate") or {}).get("photo_asset_ids") or []
    photos = [(a.id, a.filename, a.mime, a.content) for a in db.query(Asset).filter(Asset.id.in_(photo_ids), Asset.task_id == event.task_id, Asset.kind == "evidence")]
    
    product = (db.query(Asset).filter(Asset.task_id == event.task_id, Asset.kind == "product")
               .order_by(Asset.id).first())
    event.snapshot = {**snapshot, "status": "sending", "message": "飞书提醒正在发送，结果未确认时请勿重复提交",
                      "attempted_at": datetime.now().isoformat()}
    db.commit()
    status, message, message_id = "not_sent", "", None
    attempted = False
    try:
        if not eligible:
            message = "任务或原运营审核权限已变化，未发送飞书提醒"
        elif not callback_configured():
            message = "美工审核主应用的卡片回调尚未启用，未发送可操作卡片；审核任务已保存"
        elif len(photos) != len(photo_ids) or any(not mime.startswith("image/") for _, _, mime, _ in photos):
            message = "实拍图片归属或格式异常，未发送卡片"
        else:
            client = verified_client()
            uid = get_feishu_uid(phone)
            if not uid:
                message = "原运营未匹配飞书账号，未发送提醒；请核对员工手机号"
            else:
                open_id = recipient_open_id(client, uid)
                images, image_note = [], ""
                
                
                
                if product is not None and (product.mime or "").startswith("image/"):
                    key = upload_image(product.content, product.filename, product.mime, client=client)
                    if key:
                        images.append((key, "商品图"))
                    else:
                        image_note = "（商品图上传飞书失败，未显示；可在 ERP 任务详情查看）"
                elif product is None:
                    image_note = "（本任务没有商品图）"
                for _, filename, mime, content in photos:
                    key = upload_image(content, filename, mime, client=client)
                    if not key:
                        raise ValueError("review image upload failed")
                    images.append((key, "采购实拍图"))
                snapshot = {**snapshot, "recipient_user_id": uid, "recipient_open_id": open_id,
                            "app_id": (config.get("feishu") or {}).get("app_id"),
                            "image_note": image_note}
                snapshot["card"] = review_cards.pending(snapshot, event_id, images)
                event = db.get(Event, event_id)
                event.snapshot = {**event.snapshot, **snapshot, "status": "sending"}
                db.commit()
                attempted = True
                response = send_card(uid, snapshot["card"], receive_id_type="user_id", client=client)
                if response.get("ok") and response.get("message_id"):
                    status, message_id = "sent", response["message_id"]
                    message = f"已通过{EXPECTED_BOT_NAME}发送审核卡片给 {snapshot['recipient_name']}"
                else:
                    status = "unknown"
                    message = "飞书发送结果未确认，请先核对收件消息；不要重复提交寻源结果"
    except FeishuNotConfigured:
        message = "美工审核通知应用未配置或身份核验未通过，未发送飞书提醒"
    except Exception as exc:
        status = "unknown" if attempted else "not_sent"
        message = "飞书发送结果待核对，请勿重复提交" if attempted else "飞书身份或账号查询失败，未发送提醒"
        logger.warning("supply_chain.review_notice_failed event_id=%s error_type=%s", event_id, type(exc).__name__)
    try:
        event = db.query(Event).filter_by(id=event_id).populate_existing().with_for_update().one()
        event.snapshot = {**event.snapshot, "status": status, "message": message, "message_id": message_id}
        event.note = message
        db.commit()
    except Exception:
        db.rollback()
        logger.error("supply_chain.review_notice_audit_failed event_id=%s", event_id)
        return {"status": "unknown", "message": "审核已提交；飞书结果留档失败，请核对收件消息"}
    return public(event)



ASSIGN_ACTION = review_cards.ASSIGN_ACTION


def _portal_base():
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.hostname not in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
                 and not parsed.username and not parsed.password
                 and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    return base if valid else ""


def buyer_url():
    """采购端入口。分配通知不指向单个任务 —— 一张卡可能覆盖一批。"""
    base = _portal_base()
    return f"{base}/#/supply-chain/index" if base else None


def prepare_assignment(db, tasks, actor):
    """在事务里记下「要通知采购」，返回 event id 列表。**不在这里发送。**

    每个任务留一条痕（任务详情的事件流里看得到「已通知采购」），但发送时合成一张卡 ——
    主管一次批量分 20 个任务，发 20 张卡等于没通知。

    同一个任务重复分配给**同一个人**不会重复记：分配台上手滑点两次不该发两张卡。
    改派给别人则会记一条新的 —— 那是真的需要通知新的人。
    """
    tasks = [t for t in tasks if t.assignee_id]
    if not tasks or len({t.assignee_id for t in tasks}) != 1:
        return []
    assignee = db.get(User, tasks[0].assignee_id)
    if assignee is None:
        return []
    events = []
    for task in tasks:
        latest = (db.query(Event).filter_by(task_id=task.id, action=ASSIGN_ACTION)
                  .order_by(Event.id.desc()).first())
        if latest and latest.snapshot.get("assignee_id") == task.assignee_id \
                and latest.snapshot.get("status") == "sent":
            continue
        event = Event(task_id=task.id, action=ASSIGN_ACTION, actor_id=actor.id,
                      actor_name=actor.full_name or actor.username,
                      note=f"待通知采购 {assignee.full_name or assignee.username}",
                      snapshot={"version": task.version, "assignee_id": task.assignee_id,
                                "assignee_name": assignee.full_name or assignee.username,
                                "sku": task.sku, "product_name": task.product_name,
                                "due_date": task.due_date.isoformat() if task.due_date else None,
                                "status": "pending", "message": "分配通知待发送"})
        db.add(event)
        events.append(event)
    db.flush()
    return [event.id for event in events]


def deliver_assignment(db, event_ids):
    """发一张「新的寻源任务」卡。**整段 fail-soft** —— 通知发不出去不能让分配失败。

    ★ 这张卡没有按钮，所以不查 `callback_configured()`：卡片回调没开时审核卡发不了
      （按钮点了没人接），纯通知卡照发。
    """
    if not event_ids:
        return
    status, message = "not_sent", ""
    try:
        events = db.query(Event).filter(Event.id.in_(event_ids)).order_by(Event.id).all()
        if not events:
            return
        assignee = db.get(User, events[0].snapshot.get("assignee_id"))
        items = [{k: event.snapshot.get(k) for k in ("sku", "product_name", "due_date")}
                 for event in events]
        actor_name = events[0].actor_name or "供应链主管"
        uid = get_feishu_uid(_normalize_phone(assignee.phone or assignee.username)) if assignee else None
        if not uid:
            message = "采购未匹配飞书账号，未发送分配通知；请核对员工手机号"
        else:
            card = review_cards.assigned(items, actor_name, buyer_url())
            response = send_card(uid, card, receive_id_type="user_id", client=verified_client())
            if response.get("ok") and response.get("message_id"):
                name = assignee.full_name or assignee.username
                status, message = "sent", f"已通知采购 {name}（{len(items)} 个任务）"
            else:
                status, message = "unknown", "飞书发送结果未确认，请核对采购是否收到"
    except FeishuNotConfigured:
        message = "飞书应用未配置或身份核验未通过，未发送分配通知"
    except Exception as exc:  # noqa: BLE001 通知失败绝不影响分配本身
        status, message = "unknown", "分配通知发送异常，请核对采购是否收到"
        logger.warning("supply_chain.assign_notice_failed ids=%s error_type=%s",
                       event_ids, type(exc).__name__)
    try:
        for event in db.query(Event).filter(Event.id.in_(event_ids)):
            event.snapshot = {**event.snapshot, "status": status, "message": message}
            event.note = message
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.error("supply_chain.assign_notice_audit_failed ids=%s", event_ids)
