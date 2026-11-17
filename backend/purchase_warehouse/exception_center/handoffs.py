"""Warehouse replies to one procurement opinion; facts are never business API calls."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import logging
from uuid import uuid4

from sqlalchemy import or_

from auth.utils import is_admin
from .models import (WarehouseException, WarehouseExceptionResolution as Resolution,
                     WarehouseResolutionHandoff as Handoff, WarehouseResolutionEvent as Event,
                     WarehouseReturnHandler)

logger = logging.getLogger(__name__)


class HandoffConflict(ValueError):
    pass


DECISION_FIELDS = ("quantity", "return_decision", "resupply_decision", "goods_disposition",
                   "return_method", "refund_amount", "deduction_amount", "warehouse_instruction")
MEANING_FIELDS = ("return_decision", "resupply_decision", "goods_disposition", "return_method", "refund_amount", "deduction_amount", "warehouse_instruction")
PHYSICAL_FIELDS = ("return_decision", "goods_disposition", "return_method")


def name_of(user):
    return (getattr(user, "full_name", None) or getattr(user, "username", None) or str(user.id))[:120]


def _is_qc(db, user):
    if is_admin(user):
        return True
    from portal.router import get_user_visible_menu_keys
    try:
        with db.begin_nested():
            keys = set(get_user_visible_menu_keys(user, db) or [])
        return bool(getattr(user, "is_active", True) and "warehouse_qc" in keys)
    except Exception:
        logger.warning("warehouse_handoff.qc_scope_lookup_failed uid=%s", getattr(user, "id", None))
        return False


def _is_returner(db, user):
    return is_admin(user) or db.query(WarehouseReturnHandler.id).filter(
        WarehouseReturnHandler.user_id == user.id).first() is not None


def _qc_user(db, uid):
    from auth.models import User
    user = db.get(User, uid) if uid else None
    return user if user is not None and user.is_active and _is_qc(db, user) else None


def lock_resolution(db, resolution_id):
    """Shared lock order: exception -> resolution -> handoff, always refresh cached rows."""
    eid = db.query(Resolution.exception_id).filter(Resolution.id == resolution_id).scalar()
    if eid is None:
        raise LookupError("处理明细不存在")
    exc = db.query(WarehouseException).filter(WarehouseException.id == eid).populate_existing().with_for_update().one()
    res = db.query(Resolution).filter(Resolution.id == resolution_id).populate_existing().with_for_update().one()
    h = None
    if res.warehouse_handoff_required:
        h = db.query(Handoff).filter(Handoff.resolution_id == res.id).populate_existing().with_for_update().one_or_none()
    return exc, res, h


def decision_snapshot(res):
    values = {k: getattr(res, k) for k in DECISION_FIELDS}
    for key in ("refund_amount", "deduction_amount"):
        values[key] = str(values[key]) if values[key] is not None else None
    return values


def _append(db, exc, res, h, action, payload, user, *, request_id=None, payload_hash=None, target=None):
    event = Event(resolution_id=res.id, exception_id=exc.id, request_id=str(request_id or uuid4()),
        payload_sha256=payload_hash or sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
        action=action, decision_revision=h.decision_revision, revision=h.revision,
        actor_id=user.id, actor_name=name_of(user), recorded_at=datetime.now(),
        payload_json=payload, receipt_json={}, voids_event_id=target)
    db.add(event)
    db.flush()
    return event


def _events(db, res):
    return db.query(Event).filter(Event.resolution_id == res.id).order_by(Event.id).all()


def _active(events):
    hidden, active = set(), []
    for event in reversed(events):
        if event.id in hidden:
            continue
        active.append(event)
        if event.voids_event_id:
            hidden.add(event.voids_event_id)
    return list(reversed(active))


def _results(events, domain):
    return [e for e in events if e.action in ("result", "correct")
            and e.payload_json.get("domain", "warehouse") == domain]


def _same_physical_scope_since(event, h, events):
    """A money-only edit must not strand a mistaken physical result forever.

    Inspect every intervening immutable decision, not merely the latest values: a
    scope changed and later changed back is still unsafe.  Legacy first replies may
    have no initial decision event; each later decision must nevertheless include
    its complete before/after snapshots and a contiguous version.
    """
    if event.decision_revision == h.decision_revision:
        return True
    if event.action not in ("result", "correct") or event.decision_revision > h.decision_revision:
        return False
    later = [e for e in events if e.action == "decision"
             and event.decision_revision < e.decision_revision <= h.decision_revision]
    if [e.decision_revision for e in later] != list(range(event.decision_revision + 1, h.decision_revision + 1)):
        return False
    previous = None
    money = {"refund_amount", "deduction_amount"}
    for decision in later:
        before, after = decision.payload_json.get("before"), decision.payload_json.get("decision")
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        if not set(DECISION_FIELDS) <= set(before) or not set(DECISION_FIELDS) <= set(after):
            return False
        if previous is not None and before != previous:
            return False
        if {k: v for k, v in before.items() if k not in money} != {k: v for k, v in after.items() if k not in money}:
            return False
        previous = after
    return bool(later)


def _scope_reviews(events, quantity):
    physical = replacement = 0
    reviews = set()
    for event in events:
        if event.action not in ("result", "correct") or event.payload_json.get("quantity") is None:
            continue
        domain = event.payload_json.get("domain", "warehouse")
        if domain == "resupply":
            replacement += event.payload_json["quantity"]
            if replacement > quantity:
                reviews.add(domain)
        else:
            physical += event.payload_json["quantity"]
            if physical > quantity:
                reviews.add(domain)
    return reviews


def _rebuild(db, res, h):
    active = _active(_events(db, res))
    reviews = _scope_reviews(active, res.quantity)
    replies = [e for e in active if e.decision_revision == h.decision_revision
               and e.action in ("receive", "blocked")]
    h.reply_status = ("received" if replies[-1].action == "receive" else "blocked") if replies else "pending"
    results = _results(active, "warehouse")
    h.completed = "warehouse" not in reviews and any(e.payload_json.get("result_scope") == "all_remaining" for e in results)
    h.partial_unknown = any(e.payload_json.get("quantity") is None for e in results)
    h.completed_quantity = None if not results or h.partial_unknown else sum(e.payload_json["quantity"] for e in results)
    h.offline_completed = any(e.payload_json.get("source") == "lingxing_manual" for e in results)
    manual = {"needs_scope_review": True, "review_domains": sorted(reviews)} if reviews else {}
    for domain in ("return", "resupply"):
        rows = _results(active, domain)
        whole = [e for e in rows if e.payload_json.get("result_scope") == "all_remaining"]
        if whole and domain not in reviews:
            last = whole[-1]
            manual[domain] = {"completed": True, "event_id": last.id, "source": "lingxing_manual",
                              "recorded_by": last.actor_name, "recorded_at": last.recorded_at.isoformat(),
                              "actual_handler": last.payload_json.get("actual_handler"),
                              "actual_at": last.payload_json.get("actual_at")}
    res.warehouse_result_done = bool(h.completed)
    res.warehouse_manual_json = manual
    h.updated_at = datetime.now()
    from .service import sync_resolution_status
    sync_resolution_status(res)


def _new_handoff(db, exc, res):
    from .resolution_scope import qc_assignee
    scoped, uid = qc_assignee(db, exc, res)
    qc = _qc_user(db, uid if scoped else exc.reported_by)
    h = Handoff(resolution_id=res.id, exception_id=exc.id, decision_revision=1, revision=1,
        decision_json=decision_snapshot(res), assignee_user_id=qc.id if qc else None,
        assignee_name=name_of(qc) if qc else None, reply_status="pending", completed=False,
        completed_quantity=None, partial_unknown=False, offline_completed=False,
        created_at=datetime.now(), updated_at=datetime.now())
    res.warehouse_handoff_required = True
    res.warehouse_result_done = False
    db.add(h)
    db.flush()
    return h


def _notify(db, exc, res, h, user):
    """Create one directed message in the transaction; routers push only after commit."""
    if not h.assignee_user_id or res.status == "已了结":
        return None
    from config import config
    from messages.models import Message
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    link = f"{base}/purchase-warehouse-app/exception-qc.html?resolution={res.id}" if base else ""
    message = Message(title=f"异常处理意见待回复：{exc.sku or '-'}",
        content=(f"异常 #{exc.id} · 采购单 {exc.order_sn or '-'} · {exc.sku or '-'}\n"
                 f"本条处理数量 {res.quantity}；采购意见第 {h.decision_revision} 版。\n"
                 "请核对原意见及货品范围。收到意见与实际处理分别记录，已经办完可直接补记。\n"
                 + (f"[查看本条处理意见]({link})" if link else "请从质检工作台的待处理意见查看。")),
        recipient_type="user", recipient_ids=[h.assignee_user_id], sender_id=user.id,
        popup=False, push_feishu=True, is_active=True)
    db.add(message)
    db.flush()
    return message


def _attention_snapshot(db, res, h):
    """Only changes that require procurement to act should produce a return notification."""
    if h is None or res.status == "已了结":
        return None
    reviews = (res.warehouse_manual_json or {}).get("review_domains", [])
    blocked = h.reply_status == "blocked"
    if not blocked and not reviews:
        return None
    active = _active(_events(db, res))
    latest_block = next((e for e in reversed(active) if e.action == "blocked"
                         and e.decision_revision == h.decision_revision), None)
    fields = ("quantity", "domain", "source", "result_scope", "note", "actual_handler", "actual_at")
    return {"decision_revision": h.decision_revision,
        "blocked": {"note": latest_block.payload_json.get("note") or ""} if blocked and latest_block else None,
        "scope_review": [{key: e.payload_json.get(key) for key in fields}
            for e in active if e.action in ("result", "correct") and e.payload_json.get("domain", "warehouse") in reviews]}


def _notify_owner_attention(db, exc, res, user, attention):
    if not exc.owner_user_id:
        return None
    from config import config
    from messages.models import Message
    from purchase_warehouse.navigation import exception_confirmation_url
    lines = [f"异常 #{exc.id} · 采购单 {exc.order_sn or '-'} · {exc.sku or '-'}",
             f"质检 {name_of(user)} 反馈本条意见需要核对；原处理数量 {res.quantity}。"]
    if attention["blocked"] is not None:
        lines.append("现场暂时无法按原意见执行。")
        if attention["blocked"]["note"]:
            lines.append(attention["blocked"]["note"])
    if attention["scope_review"]:
        lines.append("现场数量超出本条意见范围，实际记录已保留，请核对；未自动当作全部处理完成。")
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"[查看原异常并核对处理意见]({exception_confirmation_url(base, exc.id)})")
    message = Message(title=f"异常处理需核对：{exc.sku or '-'}", content="\n".join(lines),
        recipient_type="user", recipient_ids=[exc.owner_user_id], sender_id=user.id,
        popup=False, push_feishu=True, is_active=True)
    db.add(message)
    db.flush()
    return message


def record_decision(db, exc, res, user, *, before=None):
    """Called under the shared exception lock by procurement create/update only."""
    if exc.status in ("已关闭", "待关闭复核"):
        raise HandoffConflict("此异常已进入结案流程，请先核对当前状态")
    h = db.get(Handoff, res.id) if res.warehouse_handoff_required else None
    current = decision_snapshot(res)
    if h is None:
        h = _new_handoff(db, exc, res)
        _append(db, exc, res, h, "decision", {"before": before, "decision": current}, user)
        _rebuild(db, res, h)
        return _notify(db, exc, res, h, user)
    previous = dict(h.decision_json)
    changed = any(previous.get(k) != current.get(k) for k in MEANING_FIELDS)
    if not changed:
        return None  
    from .workflow import assert_decision_editable
    assert_decision_editable(db, res, previous, current)
    if any(previous.get(k) != current.get(k) for k in PHYSICAL_FIELDS):
        if h.completed or res.return_done or manual_done(res, "return"):
            raise HandoffConflict("已有实际办完的事实，不能改意见让货恢复；请先反馈采购核对")
        physical = [e for e in _active(_events(db, res)) if e.action in ("result", "correct")
                    and e.payload_json.get("domain", "warehouse") in ("warehouse", "return")]
        handled = sum(e.payload_json.get("quantity") or 0 for e in physical)
        unknown = any(e.payload_json.get("quantity") is None for e in physical)
        current["scope_quantity"] = None if unknown or handled >= res.quantity else res.quantity - handled
        current["scope_is_remaining"] = True
    else:
        for key in ("scope_quantity", "scope_is_remaining"):
            if key in previous:
                current[key] = previous[key]
    h.decision_revision += 1
    h.revision += 1
    h.decision_json = current
    _append(db, exc, res, h, "decision", {"before": previous, "decision": current}, user)
    _rebuild(db, res, h)
    return _notify(db, exc, res, h, user)


def manual_done(res, domain):
    return bool((getattr(res, "warehouse_manual_json", None) or {}).get(domain, {}).get("completed"))


def current_return_scope(db, res):
    if not res.warehouse_handoff_required:
        return res.quantity, None
    h = db.get(Handoff, res.id)
    if h is None:
        raise HandoffConflict("仓库交接记录缺失，请刷新核对")
    return h.decision_json.get("scope_quantity", res.quantity), h.decision_revision


def _may_read(db, exc, res, h, user):
    if is_admin(user) or exc.owner_user_id == user.id:
        return True
    if _is_qc(db, user):
        return True
    if res.return_decision and _is_returner(db, user):
        return True
    from .router import _scope
    return _scope(db, user) == "all"


def _caps(db, exc, res, h, user):
    legacy_settled = h is None and res.status == "已了结"
    open_now = exc.status != "已关闭" and not legacy_settled
    qc = _is_qc(db, user)
    assigned = is_admin(user) or (qc and ((h is not None and h.assignee_user_id == user.id)
                                         or (h is None and exc.reported_by == user.id)))
    domains = []
    if open_now:
        if assigned and not res.return_decision and res.goods_disposition != "留仓待定":
            domains.append("warehouse")
        if res.return_decision and _is_returner(db, user):
            domains.append("return")
        if res.resupply_decision and assigned:
            domains.append("resupply")
    warehouse_done = bool(h and h.completed) or res.status == "已了结"
    return {"can_reply": open_now and assigned and not warehouse_done,
        "can_result": open_now and assigned and not warehouse_done and not res.return_decision,
        "can_manage_results": open_now and assigned,
        "can_takeover": open_now and qc and not assigned,
        "can_assign": open_now and (assigned or is_admin(user)),
        "allowed_manual_domains": domains,
        "read_only_reason": None if open_now else "此记录已了结或已进入结案流程；历史未记录的确认不自动补造或重开"}


def context(db, rid, user):
    
    exc, res, h = lock_resolution(db, rid)
    if not _may_read(db, exc, res, h, user):
        raise PermissionError("无权查看此条仓库处理意见")
    events = _events(db, res) if h else []
    decision_event = next((e for e in reversed(events) if e.action == "decision"
                           and h and e.decision_revision == h.decision_revision), None)
    active = {e.id for e in _active(events)}
    caps = _caps(db, exc, res, h, user)
    from .service import _res_brief
    from .router import _reporter_name
    partial = bool(h and (h.partial_unknown or (h.completed_quantity or 0) > 0))
    review_domains = set((res.warehouse_manual_json or {}).get("review_domains", []))
    result_status = "waiting_decision" if res.goods_disposition == "留仓待定" else (
        "done" if h and h.completed else "partial" if partial else "pending")
    domains = {"warehouse": result_status}
    for domain in ("return", "resupply"):
        required = bool(getattr(res, f"{domain}_decision"))
        done = bool(getattr(res, f"{domain}_done")) or manual_done(res, domain)
        rows = _results(_active(events), domain)
        domains[domain] = "not_required" if not required else "done" if done else "partial" if rows else "pending"
    completed = h.completed_quantity if h else None
    return {"current_user": {"user_id": user.id, "name": name_of(user)},
        "exception": {"id": exc.id, "sku": exc.sku, "product_name": exc.product_name,
            "order_sn": exc.order_sn, "quantity_exception": exc.quantity_exception,
            "reported_by": exc.reported_by, "reporter_name": _reporter_name(db, exc), "status": exc.status},
        "resolution": _res_brief(res),
        "handoff": {"decision_revision": h.decision_revision if h else 0, "revision": h.revision if h else 0,
            "decision": h.decision_json if h else decision_snapshot(res),
            "decision_updated_at": decision_event.recorded_at.isoformat() if decision_event else None,
            "assignee": {"user_id": h.assignee_user_id, "name": h.assignee_name} if h and h.assignee_user_id else None,
            "reply_status": h.reply_status if h else "pending", "result_status": result_status,
            "completed_quantity": completed, "remaining_quantity": None if completed is None or review_domains else max(0, res.quantity - completed),
            "quantity_unconfirmed": completed is None, "legacy": h is None, "domain_results": domains,
            "needs_scope_review": bool(review_domains), "review_domains": sorted(review_domains)},
        "capabilities": caps,
        "history": [{"id": e.id, "action": e.action, "decision_revision": e.decision_revision,
            "actor": {"user_id": e.actor_id, "name": e.actor_name}, "recorded_at": e.recorded_at.isoformat(),
            "payload": e.payload_json, "voided": e.id not in active,
            "can_undo": (e.id in active and e.action in ("receive", "blocked", "result", "correct")
                         and h is not None and _same_physical_scope_since(e, h, events)
                         and _event_authorized(e, caps))} for e in events]}


def _event_authorized(event, caps):
    domain = event.payload_json.get("domain", "warehouse")
    return caps["can_manage_results"] if event.action in ("receive", "blocked") else (
        domain in caps["allowed_manual_domains"] if event.payload_json.get("source") == "lingxing_manual"
        else caps["can_manage_results"])


def _same_request(db, res, req, user):
    event = db.query(Event).filter(Event.request_id == str(req.request_id)).one_or_none()
    if event is None:
        return None
    if event.resolution_id != res.id or event.actor_id != user.id:
        raise PermissionError("此凭据不属于本次登记账号和处理意见")
    payload = req.model_dump(mode="json")
    digest = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if event.payload_sha256 != digest:
        raise HandoffConflict("此凭据已经用于另一份内容，请先核对原回执")
    return dict(event.receipt_json, existing=True)


def act(db, rid, req, user):
    res = db.get(Resolution, rid)
    if res is None:
        raise LookupError("处理明细不存在")
    replay = _same_request(db, res, req, user)
    if replay:
        return replay, None
    exc, res, h = lock_resolution(db, rid)
    replay = _same_request(db, res, req, user)
    if replay:
        return replay, None
    if not _may_read(db, exc, res, h, user):
        raise PermissionError("无权处理此条意见")
    caps = _caps(db, exc, res, h, user)
    if h is None and res.status == "已了结":
        raise HandoffConflict("历史处理明细已了结，不能通过接手或回复自动重开原结论")
    if exc.status == "已关闭" or (exc.status == "待关闭复核" and req.action not in ("undo", "correct")):
        raise HandoffConflict("异常已进入结案流程，请先核对原记录")
    if (req.expected_decision_revision, req.expected_revision) != (
            h.decision_revision if h else 0, h.revision if h else 0):
        raise HandoffConflict("意见或处理记录已经变化，请刷新后核对，原输入保留")
    attention_before = _attention_snapshot(db, res, h)
    target = None
    if req.action in ("undo", "correct"):
        rows = _events(db, res) if h else []
        active = {e.id for e in _active(rows)}
        target = next((e for e in rows if e.id == req.target_event_id), None)
        if not target or target.id not in active or target.action not in ("receive", "blocked", "result", "correct"):
            raise HandoffConflict("原记录不在当前可更正范围，请刷新核对")
        if not _same_physical_scope_since(target, h, rows):
            raise HandoffConflict("后续采购意见已改变，请先核对范围，不能直接撤销旧意见的实际结果")
        if not _event_authorized(target, caps):
            raise PermissionError("无权更正这个环节的原记录")
        if req.action == "correct" and target.action not in ("result", "correct"):
            raise HandoffConflict("只能更正实际处理结果；回复可撤销后重新记录")
        if req.action == "correct" and (req.domain, req.source) != (
                target.payload_json.get("domain", "warehouse"), target.payload_json.get("source", "warehouse")):
            raise HandoffConflict("更正不能切换到另一环节或来源，请核对原记录")
    elif req.action == "assign":
        if not (caps["can_assign"] or (caps["can_takeover"] and req.assignee_user_id == user.id)):
            raise PermissionError("只能由当前接手人转交，或由有权限的质检显式接手")
    elif req.action in ("receive", "blocked") and not caps["can_reply"]:
        raise PermissionError("请先接手本条质检处理意见")
    if req.action in ("result", "correct"):
        if req.source == "lingxing_manual":
            if req.domain not in caps["allowed_manual_domains"]:
                raise PermissionError("无权确认此环节已在领星处理")
        elif not (caps["can_manage_results"] if req.action == "correct" else caps["can_result"]):
            raise PermissionError("只有当前接手质检或管理员可以记录现场结果")
        if res.goods_disposition == "留仓待定" and req.domain == "warehouse" and req.result_scope == "all_remaining":
            raise HandoffConflict("留仓待定仍需后续处理意见，可以记录部分事实或反馈，不能直接办结")
        rows = [e for e in _active(_events(db, res)) if not target or e.id != target.id] if h else []
        values = _results(rows, req.domain)
        if req.action == "result" and any(e.payload_json.get("result_scope") == "all_remaining" for e in values):
            raise HandoffConflict("本环节已记录全范围处理完成；需要纠错请更正或撤销原记录")
    if h is None:
        h = _new_handoff(db, exc, res)
        
        h.revision = 0
    if req.action == "assign":
        assignee = _qc_user(db, req.assignee_user_id)
        if assignee is None:
            raise HandoffConflict("接手人必须是在职且有质检权限的人员")
        h.assignee_user_id, h.assignee_name = assignee.id, name_of(assignee)
    h.revision += 1
    payload = req.model_dump(mode="json")
    digest = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    event = _append(db, exc, res, h, req.action, payload, user, request_id=req.request_id,
                    payload_hash=digest, target=target.id if target else None)
    _rebuild(db, res, h)
    if exc.status == "待关闭复核" and res.status != "已了结":
        exc.status = "处理中"
    message = _notify(db, exc, res, h, user) if req.action == "assign" else None
    attention_after = _attention_snapshot(db, res, h)
    if attention_after is not None and attention_after != attention_before:
        message = _notify_owner_attention(db, exc, res, user, attention_after)
    receipt = {"ok": True, "request_id": str(req.request_id), "event_id": event.id,
        "decision_revision": h.decision_revision, "revision": h.revision, "status": res.status,
        "existing": False, "notification_status": "created" if message else "none"}
    event.receipt_json = receipt
    db.flush()
    return receipt, message


def request_status(db, rid, request_id, user):
    exc, res, h = lock_resolution(db, rid)
    if not _may_read(db, exc, res, h, user):
        raise PermissionError("无权查询此条处理意见")
    event = db.query(Event).filter(Event.request_id == str(request_id)).one_or_none()
    if event is None:
        return {"found": False}
    if event.resolution_id != rid or event.actor_id != user.id:
        raise PermissionError("只能查询自己提交的原请求")
    return {"found": True, "receipt": dict(event.receipt_json, existing=True)}


def queue(db, user, q="", limit=50):
    if not _is_qc(db, user):
        raise PermissionError("只有有权限的质检人员可以查看处理意见待办")
    query = db.query(Handoff, Resolution, WarehouseException).join(
        Resolution, Resolution.id == Handoff.resolution_id).join(
        WarehouseException, WarehouseException.id == Handoff.exception_id).filter(
        WarehouseException.status.notin_(("已关闭", "待关闭复核")), Resolution.status != "已了结",
        or_(Handoff.assignee_user_id == user.id, Handoff.assignee_user_id.is_(None)))
    if q.strip():
        term = "%" + q.strip().replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(WarehouseException.sku.ilike(term, escape="\\"),
                                 WarehouseException.order_sn.ilike(term, escape="\\")))
    query = query.populate_existing().order_by(Handoff.updated_at.desc(), Handoff.resolution_id.desc())
    records = []
    
    for h, res, exc in query.yield_per(50):
        needs_review = bool((res.warehouse_manual_json or {}).get("needs_scope_review"))
        if h.completed and not needs_review:
            continue
        actionable = needs_review or h.reply_status != "received" or (
            not res.return_decision and not h.completed and res.goods_disposition != "留仓待定")
        if not actionable:
            continue
        records.append({"resolution_id": res.id, "exception_id": exc.id, "sku": exc.sku,
            "product_name": exc.product_name, "order_sn": exc.order_sn, "quantity": res.quantity,
            "exception_status": exc.status, "decision_revision": h.decision_revision, "revision": h.revision,
            "assignee": {"user_id": h.assignee_user_id, "name": h.assignee_name} if h.assignee_user_id else None,
            "reply_status": h.reply_status, "result_status": "waiting_decision" if res.goods_disposition == "留仓待定" else
                "done" if h.completed else "partial" if h.partial_unknown or (h.completed_quantity or 0) else "pending",
            "legacy": False})
        records[-1]["needs_scope_review"] = needs_review
        if len(records) > limit:
            break
    return {"records": records[:limit], "has_more": len(records) > limit}


def assignees(db, user, q=""):
    if not _is_qc(db, user):
        raise PermissionError("只有质检人员可以选择接手人员")
    from auth.models import User
    query = db.query(User).filter(User.is_active.is_(True))
    if q.strip():
        query = query.filter(or_(User.full_name.contains(q.strip()), User.username.contains(q.strip())))
    records = []
    for candidate in query.order_by(User.id).yield_per(50):
        if _is_qc(db, candidate):
            records.append({"user_id": candidate.id, "name": name_of(candidate)})
            if len(records) == 20:
                break
    return {"records": records}
