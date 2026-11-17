"""Explicit purchaser-triggered Athena cards. Never sends during assignment."""
import copy
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlsplit
from types import SimpleNamespace

from sqlalchemy import select

from auth.models import User
from config import config
from procurement_clearance import records, workflow as w, service
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review, ClearanceAssignment as Assignment

BOT_NAME = "雅典娜"
COOLDOWN = timedelta(minutes=10)


class ReminderError(ValueError):
    """Safe, user-visible delivery diagnostic without credentials."""


def configuration_warning():
    cfg = config.get("feishu") or {}
    if not cfg.get("enabled"):
        return "雅典娜飞书应用未启用，暂不能发送"
    for key, label in [("app_id", "FEISHU_APP_ID"), ("app_secret", "FEISHU_APP_SECRET")]:
        value = str(cfg.get(key) or "").strip()
        if not value or value.startswith("REPLACE_ME"):
            return f"未配置{label}，暂不能发送雅典娜卡片"
    try:
        portal_base()
    except ValueError as exc:
        return str(exc)
    return ""


def portal_base():
    base = str((config.get("procurement_clearance") or {}).get("portal_base_url") or (config.get("app") or {}).get("portal_base_url") or "").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or parsed.hostname in {None, "localhost", "127.0.0.1", "0.0.0.0", "::1"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ReminderError("门户可访问地址未配置，暂不能发送卡片链接")
    return base


def verified_client():
    from feishu.client import _build_client
    import lark_oapi as lark
    client = _build_client(timeout=8)
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
        .uri("/open-apis/bot/v3/info").token_types({lark.AccessTokenType.TENANT}).build())
    response = client.request(request)
    info = json.loads(response.raw.content)
    if info.get("code") != 0 or (info.get("bot") or {}).get("app_name") != BOT_NAME:
        raise ReminderError("飞书机器人身份未验证为雅典娜，未发送")
    return client


def timestamp(value):
    if not value:
        return None
    date = datetime.fromisoformat(value)
    return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date


def record_delivery(run_id, request_id, task_id, status, **details):
    """Keep every request/recipient and transition, independently of the latest task state.

    Commit the exact outgoing card and recipient before calling Feishu. If this
    database write fails, delivery must not proceed.
    """
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id).with_for_update()).scalar_one()
        summary = copy.deepcopy(run.summary or {})
        entry = summary.setdefault('notificationHistory', {}).setdefault(request_id, {}).setdefault(task_id,
            dict(requestId=request_id, taskId=task_id, conversionId=run_id,
                 operatorId=run.user_id, channel='feishu', botName=BOT_NAME, legacyRequest=True))
        at = records.now().isoformat()
        entry.update(details, status=status, updatedAt=at)
        entry.setdefault('events', []).append(dict(status=status, at=at, **details))
        run.summary = summary
        db.commit()


def eligibility(task, snapshot):
    if task.status == "submitted":
        return False, "方案已完成，无需提醒"
    if task.notification in {"sending", "unknown"}:
        return False, "正在发送或结果待核实，请勿重复发送"
    at = timestamp(snapshot.get("at"))
    if task.notification == "pending" and (not at or records.now() - at < timedelta(minutes=2)):
        return False, "已排队发送，请稍候"
    sent = timestamp(snapshot.get("lastSentAt"))
    if sent and records.now() - sent < COOLDOWN:
        return False, "10分钟内已提醒，请稍后再试"
    return True, ""


def preview(uid, run_id):
    conversion = records.get(uid, run_id)
    if conversion["step"] != 3:
        w.fail("请先进入运营方案填写阶段")
    with records.SessionLocal() as db:
        reviews = {r.file_key: r for r in db.query(Review).filter_by(conversion_id=run_id, owner_id=uid)}
        items = []
        for task in db.query(Assignment).filter_by(conversion_id=run_id, owner_id=uid).order_by(Assignment.file_key, Assignment.group_name):
            review = reviews.get(task.file_key)
            if not review or review.status != "assigned":
                continue
            person = db.get(User, task.user_id)
            snapshot = review.payload.get("reminderState", {}).get(task.id, {})
            eligible, note = eligibility(task, snapshot)
            if not person or not person.is_active:
                eligible, note = False, "填写账号不可用"
            rows = w.scoped_rows(task, review.payload)
            if not rows:
                eligible, note = False, "当前任务没有分配明细"
            items.append({"id": task.id, "version": task.version, "name": person.full_name if person else "账号已移除",
                "file": service.LABELS[task.file_key], "scope": task.group_name, "rows": len(rows),
                "status": task.status, "deliveryStatus": task.notification, "note": note or ("尚未发送雅典娜提醒" if task.notification == "disabled" else task.notification_note),
                "eligible": eligible, "lastSentAt": snapshot.get("lastSentAt", "")})
    return {"items": items, "warning": configuration_warning(), "botName": BOT_NAME}


def queue(uid, run_id, request_id, requested):
    warning = configuration_warning()
    if warning:
        w.fail(warning, 409)
    expected = {item["id"]: item["version"] for item in requested}
    if len(expected) != len(requested):
        w.fail("提醒任务重复，请刷新后重试", 422)
    with records.SessionLocal() as db:
        conversion = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if conversion is None:
            w.fail("记录不存在或不属于当前账号", 404)
        if (conversion.summary or {}).get("journeyStep") != 3:
            w.fail("请先进入第三步")
        requests = copy.deepcopy((conversion.summary or {}).get("reminderRequests", {}))
        if request_id in requests:
            if requests[request_id]["taskIds"] != sorted(expected):
                w.fail("提醒请求已存在，请重新打开提醒窗口")
            return {"queued": 0, "repeat": True, "taskIds": []}
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid)
            .order_by(Review.file_key).with_for_update()).scalars().all()
        reviews = {r.file_key: r for r in reviews}
        found = db.query(Assignment).filter(Assignment.id.in_(expected), Assignment.conversion_id == run_id, Assignment.owner_id == uid).all()
        if len(found) != len(expected) or any(t.version != expected[t.id] for t in found):
            w.fail("任务或填写人已变更，请刷新预览后再发送")
        queued = []
        history = copy.deepcopy((conversion.summary or {}).get('notificationHistory', {}))
        history[request_id] = {}
        for task in found:
            review = reviews[task.file_key]
            payload = copy.deepcopy(review.payload)
            snapshot = payload.get("reminderState", {}).get(task.id, {})
            person = db.get(User, task.user_id)
            allowed, reason = eligibility(task, snapshot)
            at = records.now().isoformat()
            entry = dict(requestId=request_id, taskId=task.id, conversionId=run_id,
                fileKey=task.file_key, scope=task.group_name, operatorId=uid,
                recipientId=task.user_id, recipientName=person.full_name if person else '账号已移除',
                channel='feishu', botName=BOT_NAME, createdAt=at, status='pending',
                events=[dict(status='pending', at=at)])
            history[request_id][task.id] = entry
            if not allowed or review.status != "assigned" or not person or not person.is_active or not w.scoped_rows(task, payload):
                note = reason or '任务、填写账号或分配明细不可用'
                entry.update(status='skipped', note=note, updatedAt=at,
                    events=[dict(status='skipped', note=note, at=at)])
                continue
            entry['card'] = build_card(task, person.full_name, w.scoped_rows(task, payload))
            payload.setdefault("reminderState", {})[task.id] = {"requestId": request_id, "status": "pending",
                "at": records.now().isoformat(), "userId": task.user_id, "lastSentAt": snapshot.get("lastSentAt", ""),
                **{k:v for k,v in snapshot.items() if k in {'portalMessageId', 'portalStatus', 'portalSentAt'}}}
            task.notification, task.notification_note = "pending", "等待雅典娜发送卡片"
            review.payload = payload
            w.audit(payload, uid, f"采购请求雅典娜提醒：{person.full_name} / {task.group_name}")
            queued.append(task.id)
        requests[request_id] = {"taskIds": sorted(expected), "at": records.now().isoformat()}
        conversion.summary = {**conversion.summary, "reminderRequests": requests, 'notificationHistory': history}
        db.commit()
    return {"queued": len(queued), "repeat": False, "taskIds": queued}


def build_card(task, person_name, rows):
    url = portal_base() + "/#/clearance-plans/index?task=" + quote(task.id)
    return {"schema": "2.0", "config": {"width_mode": "default"},
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": "【采购清仓】请填写运营方案"}},
        "body": {"elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content":
                f"填写人：{person_name}\n批次：{task.conversion_id[:8]}\n文件：{service.LABELS[task.file_key]}\n分配范围：{task.group_name}\n待处理明细：{len(rows)}条\n请填写处理方式。分配有误可在门户提交反馈。"}},
            {"tag": "button", "type": "primary", "text": {"tag": "plain_text", "content": "填写运营方案"},
                "behaviors": [{"type": "open_url", "default_url": url}]}]}}


def deliver_task(task_id):
    
    with records.SessionLocal() as db:
        task = db.get(Assignment, task_id)
        if not task:
            return
        review = w.lock(db, task.owner_id, task.conversion_id, task.file_key)
        task = db.execute(select(Assignment).where(Assignment.id == task_id).execution_options(populate_existing=True)).scalar_one_or_none()
        if task is None:
            return
        payload = copy.deepcopy(review.payload)
        snapshot = payload.get("reminderState", {}).get(task_id, {})
        if task.notification != "pending" or snapshot.get("status") != "pending":
            return
        request_id = snapshot["requestId"]
        if review.status != "assigned" or task.status == "submitted" or task.user_id != snapshot["userId"]:
            task.notification, task.notification_note = "skipped", "任务已完成、撤回或调整，无需发送"
            snapshot["status"] = "skipped"
            review.payload = payload
            db.commit()
            record_delivery(task.conversion_id, request_id, task_id, 'skipped', note=task.notification_note)
            return
        person = db.get(User, task.user_id)
        username = person.username if person and person.is_active else None
        name = person.full_name if person else "账号已移除"
        rows = w.scoped_rows(task, payload)
        if username and rows:
            from procurement_clearance import portal_reminders
            snapshot['portalMessageId'], snapshot['portalSentAt'] = portal_reminders.create(db, task.owner_id, task.user_id, len(rows), task=True,
                previous_id=snapshot.get('portalMessageId'), previous_at=snapshot.get('portalSentAt'))
            snapshot['portalStatus'] = 'sent'
        task.notification, task.notification_note = "sending", "雅典娜卡片发送中"
        snapshot["status"] = "sending"
        review.payload = payload
        run_id, key, uid = task.conversion_id, task.file_key, task.owner_id
        card_task = SimpleNamespace(id=task.id, conversion_id=run_id, file_key=key, group_name=task.group_name)
        db.commit()
    attempted = False
    try:
        if not username or not rows:
            raise ReminderError("填写账号或任务不可用")
        card = build_card(card_task, name, rows)
        from feishu.user_map import get_feishu_uid, reset_user_map
        from feishu.service import send_card
        receiver = get_feishu_uid(username)
        if not receiver:
            reset_user_map()
            receiver = get_feishu_uid(username)
        if not receiver:
            raise ReminderError("填写人未匹配飞书账号，未发送")
        client = verified_client()
        record_delivery(run_id, request_id, task_id, 'sending', card=card,
            receiver=receiver, receiveIdType='user_id', recipientName=name,
            portalMessageId=snapshot.get('portalMessageId'), portalStatus=snapshot.get('portalStatus'))
        attempted = True
        result = send_card(receiver, card, receive_id_type="user_id", client=client)
        status = "sent" if result.get("ok") and result.get("message_id") else "unknown" if result.get("ok") or result.get("code", -1) == -1 else "failed"
        note = "雅典娜卡片已发送" if status == "sent" else "发送结果待核实，请勿重复发送" if status == "unknown" else "飞书拒绝发送，请检查应用可见范围及账号映射"
        message_id = result.get("message_id", "")
    except Exception as exc:
        status = "unknown" if attempted else "failed"
        note = "发送结果待核实，请勿重复发送" if attempted else str(exc) if isinstance(exc, ReminderError) else "雅典娜身份、账号映射或网络检查失败，未发送"
        message_id = ""
    record_delivery(run_id, request_id, task_id, status, note=note[:255], messageId=message_id,
                    portalMessageId=snapshot.get('portalMessageId'), portalStatus=snapshot.get('portalStatus'))
    with records.SessionLocal() as db:
        review = db.get(Review, (run_id, key))
        if not review:
            return
        review = w.lock(db, uid, run_id, key)
        task = db.get(Assignment, task_id)
        payload = copy.deepcopy(review.payload)
        snapshot = payload.get("reminderState", {}).get(task_id, {})
        if not task or snapshot.get("requestId") != request_id:
            return
        task.notification, task.notification_note = status, note[:255]
        snapshot.update(status=status, note=note[:255], messageId=message_id)
        if status == "sent":
            snapshot["lastSentAt"] = records.now().isoformat()
        w.audit(payload, uid, f"雅典娜提醒{name}：{note}")
        review.payload = payload
        db.commit()


def deliver_many(task_ids):
    for task_id in task_ids:
        try:
            deliver_task(task_id)
        except Exception:
            
            import logging
            logging.getLogger(__name__).exception("clearance reminder failed task=%s", task_id)
