"""Private history workspace: only menu-authorized administrators initially."""
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from portal.menu_access import require_menu
from .intelligence_models import AiApprovalCase as Case, AiApprovalReview as Review, AiApprovalFollowup as Followup, AiApprovalAudit as Audit
from .intelligence_service import context, digest, evaluate, testing_signals

router = APIRouter(prefix="/intelligence", tags=["审批AI员工"],
    dependencies=[Depends(require_menu("approval")), Depends(require_admin)])


class AmountIn(BaseModel):
    amount: float = Field(allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class CaseIn(BaseModel):
    serial: str = Field(pattern=r"^\d{12}$")
    instance: str = Field(pattern=r"^[A-Fa-f0-9-]{36}$")
    workflow: Literal["payment", "credit"]
    status: Literal["PENDING", "APPROVED", "REJECTED", "CANCELED", "DELETED"]
    submitted_at: str
    applicant_id: str = Field(default="", max_length=100)
    applicant: str = Field(default="", max_length=100)
    approvers: list[str] = Field(default_factory=list, max_length=30)
    stores: list[str] = Field(default_factory=list, max_length=100)
    products: list[str] = Field(default_factory=list, max_length=100)
    vendor: str = Field(default="", max_length=100)
    scene: str = Field(max_length=100)
    amounts: list[AmountIn] = Field(default_factory=list, max_length=30)
    facts: str = Field(max_length=16000)
    published_comment: str = Field(default="", max_length=4000)
    source_note: str = Field(max_length=1000)

    @field_validator("submitted_at")
    @classmethod
    def aware_date(cls, value):
        date = datetime.fromisoformat(value)
        if date.tzinfo is None:
            raise ValueError("提交时间必须包含时区")
        return date.isoformat()


class ImportIn(BaseModel):
    records: list[CaseIn] = Field(min_length=1, max_length=250)


class FollowupIn(BaseModel):
    owner_id: int
    question: str = Field(min_length=5, max_length=3000)


class ResolveIn(BaseModel):
    version: int
    status: Literal["open", "resolved"]
    evidence: str = Field(min_length=5, max_length=5000)


class ContextIn(BaseModel):
    expected_hash: str = Field(min_length=64, max_length=64)
    note: str = Field(min_length=1, max_length=5000)


def get_case(db, serial):
    row = db.get(Case, serial)
    if not row:
        raise HTTPException(404, "未找到已导入审批")
    return row


def get_context(db, row):
    try:
        followups = {}
        for item in db.query(Followup).order_by(Followup.id).all():
            followups.setdefault(item.serial, []).append({"owner": item.owner_name,
                "question": item.question, "status": item.status, "evidence": item.evidence,
                "recorded_by": item.updated_by, "note": "登记不等于Owner本人签认"})
        def facts(item):
            value = dict(item.snapshot)
            if item.annotations:
                value["business_context"] = item.annotations
            if item.serial in followups:
                value["followups"] = followups[item.serial]
            return value
        return context(facts(row), [facts(r) for r in db.query(Case).all()])
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/import")
def import_cases(body: ImportIn, db: Session = Depends(get_db), user=Depends(require_admin)):
    serials = [r.serial for r in body.records]
    if len(set(serials)) != len(serials):
        raise HTTPException(422, "导入批次包含重复审批编号")
    changed = 0
    for item in body.records:
        value = item.model_dump()
        row = db.get(Case, item.serial)
        if row is None:
            row = Case(serial=item.serial, snapshot=value, input_hash=digest(value))
            db.add(row)
            changed += 1
        elif row.input_hash != digest(value):
            row.snapshot, row.input_hash = value, digest(value)
            row.imported_at = datetime.now(timezone.utc)
            changed += 1
    db.add(Audit(actor_id=user.id, action="import", detail={"serials": serials, "changed": changed}))
    db.commit()
    return {"count": len(serials), "changed": changed}


@router.get("")
def listing(q: str = Query("", max_length=100), workflow: str = "", scene: str = "",
            page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    rows = [r.snapshot for r in db.query(Case).all()]
    scenes = sorted({r["scene"] for r in rows})
    rows = [r for r in rows if (not workflow or r["workflow"] == workflow)
            and (not scene or r["scene"] == scene)
            and (not q or q.casefold() in " ".join([r["serial"], r["applicant"], *r["stores"], r["facts"]]).casefold())]
    rows.sort(key=lambda r: (r["submitted_at"], r["serial"]), reverse=True)
    return {"items": rows[(page-1)*30:page*30], "total": len(rows), "scenes": scenes,
            "open_followups": db.query(Followup).filter(Followup.status == "open").count(),
            "reviews": db.query(Review).count(), "formal_approval_enabled": False}


@router.get("/owners")
def owners(db: Session = Depends(get_db)):
    names = ["演示人员049", "演示人员018", "演示人员033", "演示人员001"]
    users = db.query(User).filter(User.is_active.is_(True), User.full_name.in_(names)).all()
    return {"items": [{"id": u.id, "name": u.full_name} for u in users
                      if sum(x.full_name == u.full_name for x in users) == 1]}


@router.get("/signals")
def signals(db: Session = Depends(get_db)):
    return {"items": testing_signals([r.snapshot for r in db.query(Case).all()])}


@router.get("/{serial}")
def detail(serial: str, db: Session = Depends(get_db)):
    row = get_case(db, serial)
    payload = get_context(db, row)
    review = db.query(Review).filter(Review.serial == serial).order_by(Review.id.desc()).first()
    history = db.query(Review).filter(Review.serial == serial).order_by(Review.id.desc()).all()
    tasks = db.query(Followup).filter(Followup.serial == serial).order_by(Followup.id.desc()).all()
    def show(r):
        return {"id": r.id, "result": r.result, "model": r.model,
                "created_at": r.created_at.isoformat(), "current": r.context_hash == digest(payload)}
    return {**payload, "edit_hash": digest({"source": row.input_hash, "annotations": row.annotations}),
            "review": show(review) if review else None,
            "review_history": [show(r) for r in history],
            "followups": [{"id": t.id, "owner_name": t.owner_name, "question": t.question,
                           "status": t.status, "version": t.version, "evidence": t.evidence,
                           "updated_by": t.updated_by} for t in tasks]}


@router.put("/{serial}/context")
def supplement(serial: str, body: ContextIn, db: Session = Depends(get_db), user=Depends(require_admin)):
    row = db.query(Case).filter(Case.serial == serial).with_for_update().first()
    if not row:
        raise HTTPException(404, "未找到已导入审批")
    if body.expected_hash != digest({"source": row.input_hash, "annotations": row.annotations}):
        raise HTTPException(409, "资料已变化，请刷新后补充")
    before = row.annotations
    row.annotations = {"note": body.note, "actor_id": user.id,
                       "recorded_at": datetime.now(timezone.utc).isoformat(),
                       "confirmation": "操作者补充的业务上下文，不代替Owner阶段签认"}
    db.add(Audit(actor_id=user.id, action="context_update", detail={"serial": serial,
                 "before": before, "after": row.annotations}))
    db.commit()
    return {"ok": True}


@router.post("/{serial}/evaluate")
def run_review(serial: str, db: Session = Depends(get_db), user=Depends(require_admin)):
    row = get_case(db, serial)
    payload = get_context(db, row)
    expected = digest(payload)
    try:
        result, model = evaluate(payload)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(502, "DeepSeek结果未通过校验，未保存，请检查模型配置或重试")
    except Exception:
        raise HTTPException(502, "DeepSeek暂不可用，未保存评价")
    db.expire_all()
    if digest(get_context(db, get_case(db, serial))) != expected:
        raise HTTPException(409, "评价期间历史已更新，请重新评价")
    db.add(Review(serial=serial, context_hash=expected, context_snapshot=payload, result=result, model=model, actor_id=user.id))
    db.add(Audit(actor_id=user.id, action="evaluate", detail={"serial": serial, "context_hash": expected}))
    db.commit()
    return {"ok": True}


@router.post("/{serial}/followups")
def create_followup(serial: str, body: FollowupIn, db: Session = Depends(get_db), user=Depends(require_admin)):
    get_case(db, serial)
    owner = db.get(User, body.owner_id)
    if not owner or not owner.is_active or owner.full_name not in {"演示人员049", "演示人员018", "演示人员033", "演示人员001"}:
        raise HTTPException(422, "请选择已指定的在职Owner")
    row = Followup(serial=serial, owner_id=owner.id, owner_name=owner.full_name,
                   question=body.question, updated_by=user.id)
    db.add(row)
    db.add(Audit(actor_id=user.id, action="followup_create", detail={"serial": serial, **body.model_dump()}))
    db.commit()
    return {"id": row.id}


@router.put("/followups/{task_id}")
def resolve_followup(task_id: int, body: ResolveIn, db: Session = Depends(get_db), user=Depends(require_admin)):
    row = db.query(Followup).filter(Followup.id == task_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "跟进记录不存在")
    if row.version != body.version:
        raise HTTPException(409, "记录已变化，请刷新")
    before = {"status": row.status, "evidence": row.evidence}
    row.status, row.evidence = body.status, body.evidence
    row.version += 1
    row.updated_by, row.updated_at = user.id, datetime.now(timezone.utc)
    db.add(Audit(actor_id=user.id, action="followup_update",
                 detail={"task_id": task_id, "before": before, "after": body.model_dump(),
                         "note": "操作者登记处理证据，不代表Owner本人签认"}))
    db.commit()
    return {"ok": True}
