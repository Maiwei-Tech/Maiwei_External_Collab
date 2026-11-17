"""Logged-in, narrowly scoped leader review; a todo's done flag is never approval."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from auth.utils import is_admin
from database import get_db
from supply_chain import access as acl, reference_reviews as reviews, service as svc
from supply_chain.models import Asset, ReferenceReview, RegistrationJob, Task
from supply_chain.schemas import Version
from todo.models import TodoDispatch

router = APIRouter()


class RequestReview(Version):
    job_id: int = Field(gt=0, strict=True)


class Decision(Version):
    task_version: int = Field(ge=1)
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=2000)


def context(rid, user, db, *, lock=False):
    row = db.get(ReferenceReview, rid)
    if not row:
        raise HTTPException(404, "复核不存在或无权访问")
    task_query = db.query(Task).filter_by(id=row.task_id)
    
    task = (task_query.populate_existing().with_for_update(key_share=True) if lock else task_query).one()
    people = reviews.leaders(db, task)
    if user.id != task.requester_id and user.id not in {p.id for p in people} and not is_admin(user):
        raise HTTPException(404, "复核不存在或已不在当前管理范围")
    job_query = db.query(RegistrationJob).filter_by(id=row.job_id)
    job = (job_query.populate_existing().with_for_update() if lock else job_query).one()
    if lock:
        row = db.query(ReferenceReview).filter_by(id=rid).populate_existing().with_for_update().one()
    return row, task, job, people


def info(row, task, job, people, user, db):
    check = (job.progress or {}).get("checks", {}).get("company_reference", {})
    newest = db.query(RegistrationJob.id).filter_by(task_id=task.id).order_by(RegistrationJob.id.desc()).first()
    valid = newest and newest[0] == job.id and reviews.same_context(row, job, check) and task.status == "approved"
    status = row.status if valid else "obsolete"
    reviewer = user.id in {p.id for p in people}
    matches = []
    if reviewer or is_admin(user):
        for match in row.matches if valid else []:
            owner_id = str(match.get("owner_id") or "").removeprefix("uid:")
            owner = db.get(User, int(owner_id)) if owner_id.isdigit() else None
            matches.append({k: match.get(k) for k in ("sku", "asin", "site")}
                           | {"owner_name": (owner.full_name or owner.username) if owner else "待核对"})
    requester = db.get(User, task.requester_id)
    return {"id": row.id, "version": row.version, "task_id": task.id, "task_version": task.version,
        "sku": task.sku, "product_name": job.snapshot["product_name"], "status": status,
        "requester_name": (requester.full_name or requester.username) if requester else "原运营（待核对）",
        "reviewer_names": [p.full_name or p.username for p in people],
        "matches": matches, "created_at": row.created_at, "decided_at": row.decided_at,
        "decided_by_name": row.decided_by_name, "note": row.note,
        "image_asset_ids": job.snapshot.get("image_asset_ids", []) if valid else [],
        "can_decide": bool(valid and row.status == "pending" and reviewer and reviews.safe_job(task, job)),
        "registration_status": job.status, "registration_message": job.message}


@router.get("/reference-reviews/{rid}")
def detail(rid: int, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return info(*context(rid, user, db), user, db)


@router.get("/reference-reviews/{rid}/assets/{aid}")
def image(rid: int, aid: int, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row, task, job, people = context(rid, user, db)
    if not reviews.same_context(row, job, (job.progress or {}).get("checks", {}).get("company_reference", {})):
        raise HTTPException(409, "本轮资料已变化，请刷新复核")
    asset = db.query(Asset).filter(Asset.id == aid, Asset.task_id == task.id, Asset.kind == "product").first()
    if aid not in job.snapshot.get("image_asset_ids", []) or not asset:
        raise HTTPException(404, "没有此商品图片")
    return Response(asset.content, media_type=asset.mime, headers={"Cache-Control": "private, no-store"})


@router.post("/reference-reviews/{rid}/decision")
def decide(rid: int, body: Decision, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    from supply_chain.router import atomic
    with atomic(db):
        row, task, job, people = context(rid, user, db, lock=True)
        state = info(row, task, job, people, user, db)
        if user.id not in {p.id for p in people}:
            raise HTTPException(403, "仅申请人所属部门的当前在职组长可审批，申请人不能自批")
        if row.version != body.version or task.version != body.task_version or not state["can_decide"]:
            raise HTTPException(409, "复核已处理、资料或权限已变化，请刷新查看最新状态")
        row.status = "approved" if body.decision == "approve" else "rejected"
        row.version += 1
        row.decided_by_id, row.decided_by_name = user.id, svc.name(user)
        row.note, row.decided_at, row.updated_at = body.note, datetime.now(), datetime.now()
        reviews.close_todos(db, row, "组长已批准本次录入。" if row.status == "approved" else "组长未批准本次录入。")
        reviews.mark_progress(job, row, people)
        if row.status == "approved":
            job.status, job.next_attempt_at, job.attempts = "queued", None, 0
            job.progress = {k:v for k,v in job.progress.items() if k != "stall_notified"}
            job.message = "组长已批准同质化复核，等待服务器继续原录入任务；其余检查仍执行"
        else:
            job.message = "组长未批准本次录入，继续保留同质化拦截" + ("：" + body.note if body.note else "")
        job.updated_at = datetime.now()
        svc.touch(task)
        svc.audit(db, task, user, "reference_review_decided", body.note,
            review_id=row.id, job_id=job.id, decision=body.decision,
            snapshot_hash=row.snapshot_hash, match_hash=row.match_hash)
        result = info(row, task, job, people, user, db)
    return result


@router.post("/tasks/{tid}/reference-review")
def request(tid: int, body: RequestReview, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain.router import atomic
    with atomic(db):
        task = db.query(Task).filter_by(id=tid).populate_existing().with_for_update(key_share=True).one_or_none()
        if not task or (task.requester_id != user.id and not is_admin(user)):
            raise HTTPException(404, "商品不存在或无权提交复核")
        svc.version(task, body.version)
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        if not job or job.id != body.job_id:
            raise HTTPException(409, "录入版本已更新，请刷新后再操作")
        check = (job.progress or {}).get("checks", {}).get("company_reference", {})
        row = reviews.ensure(db, task, job, check, actor=user)
        if row.status != "pending":
            raise HTTPException(409, "本次复核已处理；不批准的商品需先核对或修改资料")
        result = info(row, task, job, reviews.leaders(db, task), user, db)
    
    from todo import cards
    ids = [item[0] for item in db.query(TodoDispatch.id).filter(TodoDispatch.source_key == reviews.SOURCE,
        TodoDispatch.external_id.startswith(f"sc-ref:{row.id}:u:"), TodoDispatch.notification_status == "pending")]
    db.rollback()
    for dispatch_id in ids:
        cards.deliver(db, dispatch_id)
    return result
