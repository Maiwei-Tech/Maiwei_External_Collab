"""Short Portal sessions only; no schema creation or production startup jobs."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select, exists, or_, func, case
from sqlalchemy.orm import joinedload
import database
from auth.models import User
from auth.utils import is_admin
from procurement_clearance.models import ClearanceConversion, ClearanceDownloadTicket, ClearanceAssignment, ClearanceReview


def SessionLocal():
    return database.SessionLocal()


def now():
    return datetime.now(timezone.utc)


def public(row):
    return {"id": row.id, "createdAt": row.created_at.isoformat(), "status": row.status,
            "inventoryName": row.inventory_name, "pricesName": row.prices_name,
            "summary": row.summary, "files": row.files, "issuesCount": row.issues_count,
            "error": row.error, "step": (row.summary or {}).get("journeyStep", 2 if row.status == "succeeded" else 1)}


def own(db, uid, run_id):
    row = db.query(ClearanceConversion).filter_by(id=run_id, user_id=uid).first()
    if row is None:
        raise HTTPException(404, "转换记录不存在或不属于当前账号")
    return row


def create(uid, inventory_name, prices_name, inventory, prices, overrides, draft=False):
    with SessionLocal() as db:
        row = ClearanceConversion(id=str(uuid.uuid4()), user_id=uid, created_at=now(), status="draft" if draft else "processing",
            inventory_name=inventory_name.replace("\\", "/").split("/")[-1][:255],
            prices_name=prices_name.replace("\\", "/").split("/")[-1][:255],
            inventory_sha256=hashlib.sha256(inventory).hexdigest(),
            prices_sha256=hashlib.sha256(prices).hexdigest(), overrides=overrides,
            summary={"journeyStep": 1} if draft else {}, files=[], issues_count=0, error="")
        db.add(row)
        db.commit()
        return row.id


def finish(uid, run_id, data=None, error=""):
    with SessionLocal() as db:
        row = own(db, uid, run_id)
        row.completed_at = now()
        row.status = "succeeded" if data is not None else "failed"
        row.error = error[:1000]
        if data is not None:
            if data['summary'].get('priceFile', {}).get('inheritedFromDaily'):
                row.prices_name = data['summary']['priceFile']['name']
                row.prices_sha256 = data['summary']['priceFile']['sha256']
            if data.get("inventorySha256"):
                row.inventory_sha256 = data["inventorySha256"]
            row.summary, row.files, row.issues_count = {**row.summary, **data["summary"], "journeyStep": 2}, data["files"], len(data["issues"])
        db.commit()
        return public(row)


def get(uid, run_id):
    with SessionLocal() as db:
        return public(own(db, uid, run_id))


def reader_owner(uid, run_id):
    """Resolve storage owner after checking current database identity and scope."""
    from procurement_clearance.visibility import can_view_all
    with SessionLocal() as db:
        user = db.query(User).options(joinedload(User.role)).filter_by(id=uid).first()
        row = db.get(ClearanceConversion, run_id)
        if not user or not user.is_active or not row or (row.user_id != uid and not can_view_all(user)):
            raise HTTPException(404, "记录不存在或无查看权限")
        return row.user_id


def visible_detail(uid, run_id):
    owner = reader_owner(uid, run_id)
    with SessionLocal() as db:
        name = db.get(User, owner)
        return get(owner, run_id) | {"canEdit": owner == uid, "ownerName": name.full_name if name else "账号已移除"}


def cancel(uid, run_id):
    """Owner-only removal, including workflow snapshots and outstanding tickets."""
    with SessionLocal() as db:
        row = db.execute(select(ClearanceConversion).where(
            ClearanceConversion.id == run_id, ClearanceConversion.user_id == uid
        ).with_for_update()).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "记录不存在或不属于当前账号")
        if row.status == "processing":
            raise HTTPException(409, "文件正在处理中，请处理结束后再取消")
        if any(v.get("instanceCode") or v.get("status") in {"uploading", "sending", "unknown"}
               for v in (row.summary.get("approvals") or {}).values()):
            raise HTTPException(409, "当前批次已有审批或提交结果待核实，不能清除跟踪记录")
        db.execute(select(ClearanceReview).where(ClearanceReview.conversion_id == run_id)
                   .order_by(ClearanceReview.file_key).with_for_update()).scalars().all()
        for model in (ClearanceDownloadTicket, ClearanceAssignment, ClearanceReview):
            db.execute(delete(model).where(model.conversion_id == run_id))
        db.delete(row)
        db.commit()
    return {"ok": True}


def history(uid, page, size, pending=False, view_all=False):
    with SessionLocal() as db:
        query = db.query(ClearanceConversion)
        if pending or not view_all:
            query = query.filter_by(user_id=uid)
        if pending:
            any_task = exists().where(ClearanceAssignment.conversion_id == ClearanceConversion.id)
            unfinished = exists().where(ClearanceAssignment.conversion_id == ClearanceConversion.id,
                                        ClearanceAssignment.status != "submitted")
            query = query.filter(or_(~any_task, unfinished,
                ClearanceConversion.summary["approvals"]["disposal"]["executionGate"]["eligible"].as_boolean().is_(True)))
            retained = ClearanceConversion.summary["retainedRows"].as_integer()
            query = query.filter(or_(ClearanceConversion.status != "succeeded", retained.is_(None), retained > 0))
            query = query.filter(or_(ClearanceConversion.status != "succeeded",
                ClearanceConversion.summary["filterRule"].as_string().in_(["aged120_positive_v1", "total_stock_positive_v2"])))
        total = query.count()
        rows = query.order_by(ClearanceConversion.created_at.desc(), ClearanceConversion.id.desc()).offset((page-1)*size).limit(size).all()
        progress = {rid: {"total": count, "submitted": submitted} for rid, count, submitted in db.query(
            ClearanceAssignment.conversion_id, func.count(ClearanceAssignment.id),
            func.sum(case((ClearanceAssignment.status == "submitted", 1), else_=0))
        ).filter(ClearanceAssignment.conversion_id.in_([r.id for r in rows])).group_by(ClearanceAssignment.conversion_id)}
        feedback_counts = {}
        for rid, feedback in db.query(ClearanceReview.conversion_id, ClearanceReview.payload["assignmentFeedback"]).filter(
                ClearanceReview.conversion_id.in_([r.id for r in rows])):
            feedback_counts[rid] = feedback_counts.get(rid, 0) + sum(f["status"] == "open" for f in (feedback or []))
        return {"total": total, "items": [public(r) | {"taskProgress": progress.get(r.id),
                "openFeedbackCount": feedback_counts.get(r.id, 0), "canEdit": r.user_id == uid,
                "ownerName": (db.get(User, r.user_id).full_name if db.get(User, r.user_id) else "账号已移除")} for r in rows]}


def begin_upload(uid, run_id, inventory_name, prices_name, inventory, prices, overrides):
    with SessionLocal() as db:
        row = db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                         ClearanceConversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "记录不存在")
        if row.status not in {"draft", "failed"}:
            raise HTTPException(409, "记录已上传或正在处理中，请刷新查看结果，不要重复上传")
        row.status, row.error = "processing", ""
        row.inventory_name = inventory_name.replace("\\", "/").split("/")[-1][:255]
        row.prices_name = prices_name.replace("\\", "/").split("/")[-1][:255]
        row.inventory_sha256, row.prices_sha256 = hashlib.sha256(inventory).hexdigest(), hashlib.sha256(prices).hexdigest()
        row.overrides = overrides
        db.commit()


def save_exit(uid, run_id):
    
    with SessionLocal() as db:
        row = db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                         ClearanceConversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "记录不存在")
        row.summary = {**row.summary, "savedAt": now().isoformat()}
        db.commit()
        return public(row)


def issue_ticket(uid, run_id, key):
    token = secrets.token_urlsafe(32)
    with SessionLocal() as db:
        owner = reader_owner(uid, run_id)
        if own(db, owner, run_id).status != "succeeded":
            raise HTTPException(409, "转换尚未成功，暂不能下载")
        db.execute(delete(ClearanceDownloadTicket).where(ClearanceDownloadTicket.expires_at < now()))
        db.add(ClearanceDownloadTicket(token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=uid, conversion_id=run_id, file_key=key, expires_at=now()+timedelta(minutes=2)))
        db.commit()
    return token


def validate_ticket(token, run_id, key):
    if not token or len(token) > 100:
        raise HTTPException(401, "下载凭证失效，请重新点击下载")
    with SessionLocal() as db:
        ticket = db.query(ClearanceDownloadTicket).filter_by(token_hash=hashlib.sha256(token.encode()).hexdigest(),
            conversion_id=run_id, file_key=key).first()
        expiry = ticket.expires_at if ticket else None
        if expiry is not None and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if not ticket or expiry <= now():
            raise HTTPException(401, "下载凭证失效，请重新点击下载")
        user = db.query(User).options(joinedload(User.role), joinedload(User.departments)).filter_by(id=ticket.user_id).first()
        if not user or not user.is_active:
            raise HTTPException(401, "账号不可用")
        from procurement_clearance.visibility import can_view_all
        if not is_admin(user) and not can_view_all(user):
            from portal.router import get_user_visible_menu_keys
            if "procurement_clearance" not in get_user_visible_menu_keys(user, db):
                raise HTTPException(403, "无采购清仓管理权限")
        owner = reader_owner(user.id, run_id)
        if own(db, owner, run_id).status != "succeeded":
            raise HTTPException(404, "文件不存在")
        return owner
