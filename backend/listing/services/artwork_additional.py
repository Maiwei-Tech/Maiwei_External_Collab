"""Independent additional artwork, with request CAS and resumable delivery receipts.

Callers authorize the complete SKU scope and verify the current manager/designer
roster. Mutations only flush: commit before any network upload, and never retain
the request lock while waiting on an image host. No business database is used.
"""
from contextlib import nullcontext
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError

from listing.additional_artwork_models import ArtworkAdditionalRequest as Request
from listing.additional_artwork_models import ArtworkAdditionalDelivery as Delivery
from listing.constants import biz_line_of
from listing.services.artwork_workload import FACTORS, DELIVERABLE_LABELS

UPLOAD_LEASE = timedelta(minutes=15)
ORIGINAL_DESIGNER_EDITABLE = {"pending", "assigned", "rejected"}


class ConflictError(ValueError):
    """A stale version, incompatible idempotency key or state conflict."""


def _now():
    return datetime.now()


def _identity(actor):
    uid = getattr(actor, "id", None)
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0 or not getattr(actor, "is_active", False):
        raise PermissionError("需要在职登录用户")
    return uid, str(getattr(actor, "full_name", None) or getattr(actor, "username", None) or uid)


def _manager(actor, is_manager):
    identity = _identity(actor)
    if is_manager is not True:
        raise PermissionError("仅当前美工主管可以估派和核定追加作图套数")
    return identity


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("请求编号必须是 UUID") from None


def _quantity(value, *, minimum):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or not minimum <= number <= 99 or number % Decimal("0.25"):
            raise ValueError
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"套数须为 {minimum} 至 99，步长 0.25") from None


def _text(value, limit, label):
    result = str(value or "").strip()
    if len(result) > limit:
        raise ValueError(f"{label}不能超过 {limit} 字")
    return result


def get(db, request_id, *, for_update=False):
    query = db.query(Request).filter(Request.id == request_id).populate_existing()
    row = (query.with_for_update() if for_update else query).one_or_none()
    if row is None:
        raise LookupError("追加作图需求不存在")
    return row


def _version(row, expected):
    if not isinstance(expected, int) or isinstance(expected, bool) or row.version != expected:
        raise ConflictError("需求已变化，请刷新后再操作")


def _change(db, row, expected_version, actor, event, *, detail=None, **values):
    _version(row, expected_version)
    uid, name = _identity(actor)
    history = list(row.audit or []) + [{"event": event, "actorUid": uid, "actorName": name,
        "at": _now().isoformat(), "version": expected_version + 1, **(detail or {})}]
    changed = db.query(Request).filter(Request.id == row.id, Request.version == expected_version).update(
        {**values, "version": expected_version + 1, "audit": history}, synchronize_session=False)
    if changed != 1:
        raise ConflictError("需求已变化，请刷新后再操作")
    db.flush()
    db.refresh(row)
    return row


def create_request(db, *, actor, request_key, member_skus, products, business_line,
                   deliverable_type, note="", image_language="", original_designer_name=""):
    uid, name = _identity(actor)
    key = _uuid(request_key)
    if not isinstance(member_skus, list) or not 1 <= len(member_skus) <= 50:
        raise ValueError("每个追加需求须包含 1 至 50 个 SKU")
    if any(not isinstance(s, str) or not s.strip() or len(s.strip()) > 160 for s in member_skus):
        raise ValueError("SKU 不能为空或超过 160 字")
    members = sorted(s.strip() for s in member_skus)
    if len(set(members)) != len(members):
        raise ValueError("SKU 不能重复")
    if business_line not in FACTORS or deliverable_type not in FACTORS[business_line]:
        raise ValueError("业务线或作图类型不正确")
    if (not isinstance(products, list) or len(products) != len(members)
            or any(not isinstance(p, dict) for p in products)
            or sorted(p.get("sku", "") for p in products) != members):
        raise ValueError("产品快照必须与全部成员 SKU 一致")
    by_sku = {p["sku"]: p for p in products}
    products = [dict(by_sku[sku]) for sku in members]
    note, language = _text(note, 2000, "说明"), _text(image_language, 32, "图片语言")
    original_name = _text(original_designer_name, 160, "原作图美工")
    payload = dict(memberSkus=members, businessLine=business_line, deliverableType=deliverable_type,
                   note=note, imageLanguage=language)
    
    if original_name:
        payload["originalDesignerName"] = original_name
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    
    def matching(existing):
        if existing.creator_uid != uid:
            raise PermissionError("请求编号不属于当前用户")
        if existing.payload_hash != digest:
            raise ConflictError("同一请求编号不能用于不同的需求")
        return existing
    existing = db.query(Request).filter(Request.request_key == key).one_or_none()
    if existing is not None:
        return matching(existing)
    row = Request(request_key=key, payload_hash=digest, member_skus=members, products=products,
        business_line=business_line, deliverable_type=deliverable_type,
        factor=Decimal(str(FACTORS[business_line][deliverable_type])), creator_uid=uid, creator_name=name,
        note=note, image_language=language, status="pending", version=1, created_at=_now(),
        audit=[{"event": "create", "actorUid": uid, "actorName": name, "at": _now().isoformat(),
                "version": 1, "originalDesignerName": original_name}])
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = db.query(Request).filter(Request.request_key == key).one_or_none()
        if existing is None:
            raise
        return matching(existing)
    return row


def _original_designer_name(row):
    return next((event.get("originalDesignerName", "") for event in reversed(row.audit or [])
                 if event.get("event") in {"create", "original_designer"}), "")


def set_original_designer(db, *, actor, request_id, expected_version, original_designer_name):
    uid, _ = _identity(actor)
    row = get(db, request_id, for_update=True)
    if uid != row.creator_uid:
        raise PermissionError("仅提交需求的运营可以填写原作图美工")
    _version(row, expected_version)
    if row.status not in ORIGINAL_DESIGNER_EDITABLE or db.query(Delivery.id).filter(
            Delivery.request_id == row.id, Delivery.status == "uploading").first():
        raise ConflictError("需求正在交付、待审核或已结束，不能修改原作图美工")
    name = _text(original_designer_name, 160, "原作图美工")
    if not name:
        raise ValueError("请填写原作图美工姓名")
    return _change(db, row, expected_version, actor, "original_designer", detail={
        "previousOriginalDesignerName": _original_designer_name(row),
        "originalDesignerName": name})


def assign_request(db, *, actor, is_manager, request_id, expected_version, designer_uid,
                   designer_name, required_sets):
    _manager(actor, is_manager)
    if not isinstance(designer_uid, int) or isinstance(designer_uid, bool) or designer_uid <= 0:
        raise ValueError("请选择当前在职美工")
    name = _text(designer_name, 160, "美工姓名")
    if not name:
        raise ValueError("美工姓名不能为空")
    amount = _quantity(required_sets, minimum=Decimal("0"))
    row = get(db, request_id, for_update=True)
    _version(row, expected_version)
    if row.status not in {"pending", "assigned", "rejected"}:
        raise ConflictError("需求正在交付、待审核或已结束，不能估派")
    if db.query(Delivery.id).filter(Delivery.request_id == row.id, Delivery.status == "uploading").first():
        raise ConflictError("已有图片正在上传，不能估派")
    return _change(db, row, expected_version, actor, "assign", status="assigned",
        designer_uid=designer_uid, designer_name=name, required_sets=amount, assigned_at=_now(),
        detail={"designerUid": designer_uid, "designerName": name, "requiredSets": float(amount)})


def cancel_request(db, *, actor, request_id, expected_version, is_manager=False, reason=""):
    uid, _ = _identity(actor)
    row = get(db, request_id, for_update=True)
    if uid != row.creator_uid and is_manager is not True:
        raise PermissionError("仅申请人或美工主管可以取消")
    _version(row, expected_version)
    deliveries = db.query(Delivery).filter(Delivery.request_id == row.id).all()
    if row.status not in {"pending", "assigned", "rejected"} or any(
            d.status in {"ready", "uploading"} or any(d.image_urls or []) for d in deliveries):
        raise ConflictError("已有交付或需求已结束，不能取消")
    return _change(db, row, expected_version, actor, "cancel", status="cancelled",
                   detail={"reason": _text(reason, 2000, "取消说明")})


def _upload_identity(actor, row):
    uid, name = _identity(actor)
    if row.designer_uid != uid:
        raise PermissionError("仅当前受派美工可以上传此需求")
    return uid, name


def prepare_upload(db, *, actor, request_id, expected_version, upload_key, fingerprints):
    key = _uuid(upload_key)
    if (not isinstance(fingerprints, list) or not 1 <= len(fingerprints) <= 200
            or any(not isinstance(f, str) or not re.fullmatch(r"[0-9a-f]{64}", f) for f in fingerprints)
            or len(set(fingerprints)) != len(fingerprints)):
        raise ValueError("上传须包含 1 至 200 张不重复图片的 SHA256")
    row = get(db, request_id, for_update=True)
    uid, name = _upload_identity(actor, row)
    existing = db.query(Delivery).filter(Delivery.upload_key == key).populate_existing().one_or_none()
    if existing is not None:
        if existing.request_id != row.id or existing.uploader_uid != uid or existing.fingerprints != fingerprints:
            raise ConflictError("上传编号已用于其他需求、人员或图片")
        if existing.status == "ready":
            return existing
        if existing.id != row.current_delivery_id:
            raise ConflictError("该上传已被后续交付替代")
        if existing.status == "uploading":
            if row.status != "uploading" or row.version != existing.request_version:
                raise ConflictError("上传所属需求已变化")
            if existing.updated_at > _now() - UPLOAD_LEASE:
                raise ConflictError("图片正在上传，请稍后查看；不要重复提交")
    _version(row, expected_version)
    expired = existing is not None and existing.status == "uploading"
    if (row.status not in {"assigned", "rejected"} and not expired) or row.required_sets is None:
        raise ConflictError("请先由主管估派，或等待当前交付审核")
    active = db.query(Delivery.id).filter(Delivery.request_id == row.id, Delivery.status == "uploading")
    if existing is not None:
        active = active.filter(Delivery.id != existing.id)
    if active.first():
        raise ConflictError("该需求已有正在进行的上传")
    item = existing or Delivery(upload_key=key, request_id=row.id, fingerprints=fingerprints,
        image_urls=[None] * len(fingerprints), uploader_uid=uid, uploader_name=name, created_at=_now())
    item.status, item.error, item.request_version = "uploading", None, row.version + 1
    item.lease_token, item.updated_at = str(uuid4()), _now()
    if existing is None:
        try:
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            raise ConflictError("上传编号已被使用，请刷新后查看原上传") from None
    _change(db, row, expected_version, actor, "upload_resume" if existing else "upload_start",
            status="uploading", current_delivery_id=item.id, detail={"uploadKey": key})
    db.flush()
    return item


def _delivery(db, *, actor, request_id, upload_key):
    row = get(db, request_id, for_update=True)
    uid, _ = _upload_identity(actor, row)
    item = db.query(Delivery).filter(Delivery.upload_key == _uuid(upload_key),
        Delivery.request_id == row.id).populate_existing().one_or_none()
    if item is None:
        raise LookupError("上传记录不存在")
    if item.uploader_uid != uid:
        raise PermissionError("上传记录不属于当前用户")
    return row, item


def _active_upload(row, item, lease_token):
    if (item.id != row.current_delivery_id or item.status != "uploading"
            or row.status != "uploading" or item.request_version != row.version
            or not lease_token or item.lease_token != lease_token):
        raise ConflictError("该上传已结束或需求已变化，请刷新")


def append_upload(db, *, actor, request_id, upload_key, lease_token, index, url):
    row, item = _delivery(db, actor=actor, request_id=request_id, upload_key=upload_key)
    _active_upload(row, item, lease_token)
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(item.fingerprints):
        raise ValueError("图片序号不正确")
    try:
        parts = urlsplit(url)
        valid = (isinstance(url, str) and len(url) <= 4096 and parts.scheme in {"http", "https"}
                 and parts.hostname and parts.username is None and parts.password is None)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("图片地址须为有效的 HTTP(S) URL")
    urls = list(item.image_urls)
    if urls[index] and urls[index] != url:
        raise ConflictError("该图片已保存，不能覆盖上传回执")
    urls[index] = url
    item.image_urls = urls
    item.updated_at = _now()
    db.flush()
    return item


def finish_upload(db, *, actor, request_id, upload_key, lease_token):
    row, item = _delivery(db, actor=actor, request_id=request_id, upload_key=upload_key)
    if item.status == "ready":
        return item
    _active_upload(row, item, lease_token)
    if len(item.image_urls) != len(item.fingerprints) or not all(item.image_urls):
        raise ConflictError("图片尚未全部保存，不能提交审核")
    item.status, item.completed_at, item.error = "ready", _now(), None
    item.updated_at = item.completed_at
    _change(db, row, row.version, actor, "submit", status="review", submitted_at=item.completed_at,
            detail={"uploadKey": item.upload_key, "imageCount": len(item.image_urls), "deliveryId": item.id,
                    "operationsNotice": {"recipientUid": row.creator_uid}})
    db.flush()
    return item


def fail_upload(db, *, actor, request_id, upload_key, lease_token, error):
    row, item = _delivery(db, actor=actor, request_id=request_id, upload_key=upload_key)
    if item.status in {"failed", "ready"}:
        return item
    _active_upload(row, item, lease_token)
    
    message = _text(error, 500, "上传错误") or "图片上传未完成，请重试原上传"
    item.status, item.error = "failed", message
    item.updated_at = _now()
    _change(db, row, row.version, actor, "upload_failed", status="assigned",
            detail={"uploadKey": item.upload_key})
    db.flush()
    return item


def operations_approval(row):
    """Only the requester's approval of the current, unreopened delivery applies."""
    for event in reversed(row.audit or []):
        if event.get("event") in {"submit", "reopen", "reject", "operations_reject"}:
            return None
        if event.get("event") == "operations_approve":
            return event if (event.get("deliveryId") == row.current_delivery_id
                             and event.get("actorUid") == row.creator_uid) else None
    return None


def _ready_delivery(db, row):
    item = db.query(Delivery).filter(Delivery.id == row.current_delivery_id,
        Delivery.request_id == row.id).one_or_none()
    if item is None or item.status != "ready" or not item.completed_at:
        raise ConflictError("当前交付尚未完成上传")
    return item


def review_images(db, *, actor, request_id, expected_version, approved, reason=""):
    uid, _ = _identity(actor)
    row = get(db, request_id, for_update=True)
    if uid != row.creator_uid:
        raise PermissionError("仅提交本次需求的运营可以审核图片")
    _version(row, expected_version)
    if not isinstance(approved, bool):
        raise ValueError("请明确通过或驳回")
    reason = _text(reason, 2000, "验图说明")
    if not approved and not reason:
        raise ValueError("退回修改必须填写原因")
    if row.status != "review" or operations_approval(row):
        raise ConflictError("仅可审核当前待运营验图的交付")
    item = _ready_delivery(db, row)
    return _change(db, row, expected_version, actor, "operations_approve" if approved else "operations_reject",
        status="review" if approved else "rejected", final_sets=None, approved_at=None,
        detail={"deliveryId": item.id, "uploadKey": item.upload_key, "reason": reason})


def reopen_request(db, *, actor, is_manager, request_id, expected_version, reason):
    _manager(actor, is_manager)
    reason = _text(reason, 2000, "重新复核原因")
    if not reason:
        raise ValueError("重新复核必须填写原因")
    row = get(db, request_id, for_update=True)
    _version(row, expected_version)
    if row.status != "done":
        raise ConflictError("仅已完成需求可以退回运营复核")
    item = _ready_delivery(db, row)
    return _change(db, row, expected_version, actor, "reopen", status="review",
        final_sets=None, approved_at=None,
        detail={"deliveryId": item.id, "uploadKey": item.upload_key, "reason": reason,
                "previousFinalSets": float(row.final_sets) if row.final_sets is not None else None,
                "previousApprovedAt": _iso(row.approved_at)})


def review_request(db, *, actor, is_manager, request_id, expected_version, approved,
                   final_sets=None, sets_unit=None, reason=""):
    _manager(actor, is_manager)
    if not isinstance(approved, bool):
        raise ValueError("请明确通过或驳回")
    if approved and sets_unit != "performance":
        raise ValueError("核定口径已更新：请刷新页面，直接填写最终计入绩效的套数")
    reason = _text(reason, 2000, "审核说明")
    if not approved and not reason:
        raise ValueError("驳回必须填写原因")
    amount = _quantity(final_sets, minimum=Decimal(0)) if approved else None
    row = get(db, request_id, for_update=True)
    _version(row, expected_version)
    if row.status != "review":
        raise ConflictError("仅可核定待确认套数的交付，已核定结果请先退回运营复核")
    item = _ready_delivery(db, row)
    approval = operations_approval(row)
    if not approval or approval.get("uploadKey") != item.upload_key:
        raise ConflictError("请先由提交需求的运营审核本次图片，再由主管核定最终绩效套数")
    return _change(db, row, expected_version, actor, "approve" if approved else "reject",
        status="done" if approved else "rejected", final_sets=amount,
        factor=Decimal(1) if approved else row.factor,
        approved_at=_now() if approved else None,
        detail={"uploadKey": item.upload_key, "finalSets": float(amount) if amount is not None else None,
                "setsUnit": "performance" if approved else final_sets_unit(row),
                "previousFactor": float(row.factor),
                "reason": reason})


def adjust_sets(db, *, actor, is_manager, request_id, expected_version,
                final_sets, sets_unit, reason):
    """Correct a completed request's credit without reopening its delivered work."""
    _manager(actor, is_manager)
    if sets_unit != "performance":
        raise ValueError("请刷新页面，直接填写最终计入绩效的套数")
    reason = _text(reason, 2000, "修改原因")
    if not reason:
        raise ValueError("修改核定套数必须填写原因")
    amount = _quantity(final_sets, minimum=Decimal(0))
    row = get(db, request_id, for_update=True)
    _version(row, expected_version)
    if row.status != "done" or row.approved_at is None or row.final_sets is None:
        raise ConflictError("仅已完成且已核定的追加需求可以修改套数，请刷新后重试")
    item = _ready_delivery(db, row)
    if (not item.fingerprints or len(item.image_urls or []) != len(item.fingerprints)
            or any(not isinstance(url, str) or not url.strip() for url in item.image_urls)):
        raise ConflictError("当前交付图片记录不完整，请先核对交付记录")
    return _change(db, row, expected_version, actor, "performance_sets_correction",
        final_sets=amount, factor=Decimal(1),
        detail={"deliveryId": item.id, "uploadKey": item.upload_key,
                "previousFinalSets": float(row.final_sets), "previousFactor": float(row.factor),
                "previousPerformanceSets": float(row.final_sets * row.factor),
                "previousSetsUnit": final_sets_unit(row),
                "finalSets": float(amount), "performanceSets": float(amount),
                "setsUnit": "performance", "reason": reason})


def list_requests(db, *, scope_filter, request_key="", status="", designer_uid=None, limit=100):
    """A mandatory SQL scope is applied before ordering/limiting; false means no rows."""
    if scope_filter is None:
        raise PermissionError("必须提供已核验的数据范围")
    query = db.query(Request).filter(scope_filter)
    if request_key:
        query = query.filter(Request.request_key == _uuid(request_key))
    if status:
        query = query.filter(Request.status == status)
    if designer_uid is not None:
        query = query.filter(Request.designer_uid == designer_uid)
    return query.order_by(Request.created_at.desc(), Request.id.desc()).limit(max(1, min(int(limit), 500))).all()


def _iso(value):
    return value.isoformat() if value else None


def final_sets_unit(row):
    for event in reversed(row.audit or []):
        if event.get("event") in {"approve", "performance_sets_correction"}:
            return event.get("setsUnit", "actual")
    return "actual"


def serialize(db, row):
    from listing.services.artwork_additional_notice import status as notice_status

    deliveries = db.query(Delivery).filter(Delivery.request_id == row.id).order_by(Delivery.id).all()
    result = {"id": row.id, "requestKey": row.request_key, "memberSkus": row.member_skus,
        "products": row.products, "businessLine": row.business_line, "deliverableType": row.deliverable_type,
        "factor": float(row.factor), "creatorUid": row.creator_uid, "creatorName": row.creator_name,
        "note": row.note, "imageLanguage": row.image_language, "status": row.status,
        "originalDesignerName": _original_designer_name(row),
        "designerUid": row.designer_uid, "designerName": row.designer_name,
        "requiredSets": float(row.required_sets) if row.required_sets is not None else None,
        "finalSets": float(row.final_sets) if row.final_sets is not None else None,
        "finalSetsUnit": final_sets_unit(row),
        "actualSets": float(row.final_sets) if row.final_sets is not None and final_sets_unit(row) == "actual" else None,
        "performanceSets": float(row.final_sets * row.factor) if row.final_sets is not None else None,
        "currentDeliveryId": row.current_delivery_id, "version": row.version, "audit": row.audit,
        "createdAt": _iso(row.created_at), "assignedAt": _iso(row.assigned_at),
        "submittedAt": _iso(row.submitted_at), "approvedAt": _iso(row.approved_at)}
    approval = operations_approval(row)
    result["operationsReview"] = approval
    result["deliveryNotice"] = notice_status(row)
    result["reviewStage"] = ("sets" if approval else "operations") if row.status == "review" else None
    result["submittedBy"] = row.creator_name
    result["reviewReason"] = next((a.get("reason", "") for a in reversed(row.audit or [])
                                   if a.get("event") in {"approve", "reject", "operations_approve", "operations_reject", "reopen"}), "")
    current = next((d for d in deliveries if d.id == row.current_delivery_id and d.status == "ready"), None)
    result["currentImages"] = [{"id": f"{current.id}:{i}", "url": url, "name": f"图片 {i + 1}"}
                               for i, url in enumerate(current.image_urls) if url] if current else []
    result["deliveries"] = [{"id": d.id, "uploadKey": d.upload_key, "status": d.status,
        "fingerprints": d.fingerprints, "imageUrls": d.image_urls, "uploaderUid": d.uploader_uid,
        "uploaderName": d.uploader_name, "requestVersion": d.request_version,
        "createdAt": _iso(d.created_at), "updatedAt": _iso(d.updated_at),
        "completedAt": _iso(d.completed_at), "error": d.error} for d in deliveries]
    return result


def contribution_cards(*, start_dt, next_dt, designer="", business_line="", strict=False, db=None):
    """One approved delivery is counted once, using its precision completion date if supplied."""
    from listing.services import artwork_completion_dates
    try:
        if db is None:
            import database
            context = database.SessionLocal()
        else:
            context = nullcontext(db)
        with context as session:
            credited_at = artwork_completion_dates.additional_expression(
                Request.id, Delivery.completed_at, Request.business_line, db=session)
            query = session.query(Request, Delivery).join(Delivery,
                (Delivery.id == Request.current_delivery_id) & (Delivery.request_id == Request.id)).filter(
                Request.status == "done", Request.approved_at.isnot(None), Request.final_sets > 0,
                Delivery.status == "ready", credited_at >= start_dt, credited_at < next_dt)
            if designer:
                query = query.filter(Request.designer_name == designer)
            if business_line:
                query = query.filter(Request.business_line == business_line)
            result = {}
            for row, item, completion in query.add_columns(credited_at).order_by(credited_at, Request.id).all():
                product = (row.products or [{}])[0]
                
                developer = ((product.get("developer") or "")
                             if biz_line_of(row.member_skus[0]) == row.business_line else row.creator_name)
                result.setdefault(row.designer_name, []).append({
                    "sku": row.member_skus[0], "productName": f"{product.get('name') or row.member_skus[0]}（追加{DELIVERABLE_LABELS[row.deliverable_type]}）",
                    "developer": developer, "submittedBy": row.creator_name,
                    "supplierName": "", "mainImage": product.get("imageUrl"),
                    "completedAt": _iso(completion), "completedSets": float(row.final_sets * row.factor),
                    "artworkImageCount": len(item.image_urls), "isComboGroup": False,
                    "isRevisionCredit": False, "isAdditionalArtwork": True, "requestId": row.id,
                    "sourceType": "additional_artwork", "creditNote": row.note,
                    "businessLine": row.business_line, "memberSkus": row.member_skus,
                    "actualSets": float(row.final_sets) if final_sets_unit(row) == "actual" else None,
                    "finalSetsUnit": final_sets_unit(row), "deliverableType": row.deliverable_type,
                    "workloadFactor": float(row.factor)})
            return result
    except Exception as exc:
        if strict:
            raise
        logging.getLogger(__name__).warning("Additional artwork performance unavailable error_type=%s", type(exc).__name__)
        return {}
