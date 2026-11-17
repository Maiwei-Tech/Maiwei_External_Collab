from datetime import date, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from database import get_db
from mwkj2_api.inventory_router import _get_engine, _resolve_unselected_sid_filter
from portal.menu_access import require_any_menu
from . import service as s
from .models import ImprovementRecord
from .schemas import ActionInput, ReviewInput

router = APIRouter(prefix="/api/store-improvement", tags=["店铺专项改善"],
                   dependencies=[Depends(require_any_menu("amz", "amz_merchandising"))])


def access(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    try:
        with _get_engine().connect() as conn:
            allowed = _resolve_unselected_sid_filter(user, db, conn)
        if allowed is not None and str(s.SID) not in {str(v) for v in allowed}:
            raise HTTPException(403, "无权查看A89-UK专项经营数据")
    except SQLAlchemyError:
        raise HTTPException(503, "店铺权限暂无法核验，请稍后重试")
    return user


def can_review(user):
    return is_admin(user) or user.full_name == s.REVIEWER


def load_report(window, day=None):
    try:
        return s.report(window, day)
    except ValueError:
        raise HTTPException(422, "无效观察窗口")
    except s.SourceUnavailable as exc:
        raise HTTPException(503, str(exc))


@router.get("/context")
def context(user=Depends(access)):
    return {"project": s.PROJECT, "shop": s.SHOP, "sid": s.SID, "operator": s.OPERATOR,
            "reviewer": s.REVIEWER, "start": str(s.START), "end": str(s.END), "days": 32,
            "target": s.TARGET, "today": str(s.today()), "user_name": user.full_name, "user_id": user.id,
            "can_review": can_review(user), "can_write": s.START <= s.today() <= s.END,
            "currency": "CNY", "timezone": "Europe/London"}


@router.get("/report")
def get_report(window: str = Query("current", pattern=r"^(current|completed|baseline|recent|previous|week[1-5]|cumulative)$"),
               day: date | None = None, user=Depends(access)):
    result = load_report(window, day)
    if window == "current":
        result["progress"] = s.progress(result)
    return result


def serialize(row):
    return {"id": row.id, "record_key": row.record_key, "revision": row.revision,
            "kind": row.kind, "author": row.author_name, "author_id": row.author_id,
            "payload": row.payload, "evidence": row.evidence, "created_at": row.created_at.isoformat()}


def unavailable(db):
    db.rollback()
    raise HTTPException(503, "专项记录存储暂不可用；首次上线须先完成部署迁移，经营数据仍可查看")


@router.get("/records")
def records(user=Depends(access), db: Session = Depends(get_db)):
    try:
        rows = db.query(ImprovementRecord).filter_by(project=s.PROJECT).order_by(ImprovementRecord.id.desc()).all()
        return {"records": [serialize(row) for row in rows], "can_review": can_review(user)}
    except SQLAlchemyError:
        unavailable(db)


def latest(db, key):
    return db.query(ImprovementRecord).filter_by(project=s.PROJECT, record_key=key).order_by(ImprovementRecord.revision.desc()).first()


def append_record(db, user, kind, key, revision, request_id, payload, evidence):
    
    
    duplicate = db.query(ImprovementRecord).filter_by(request_id=str(request_id)).first()
    if duplicate:
        if duplicate.project != s.PROJECT or duplicate.author_id != user.id or duplicate.payload != payload:
            raise HTTPException(409, "请求标识已使用，请刷新后重试")
        return serialize(duplicate)
    current = latest(db, key)
    if (current.revision if current else 0) != revision:
        raise HTTPException(409, "记录已被更新，请刷新后再编辑")
    row = ImprovementRecord(project=s.PROJECT, record_key=key, revision=revision+1,
                            kind=kind, request_id=str(request_id), author_id=user.id,
                            author_name=user.full_name, payload=payload, evidence=evidence, created_at=s.now())
    db.add(row)
    try:
        db.commit()
        db.refresh(row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "记录已被保存或更新，请刷新核对")
    return serialize(row)


def evidence_for(report, seller_sku=""):
    
    result = {k:v for k,v in report.items() if k != "products"}
    if seller_sku:
        result["product"] = next((p for p in report["products"] if p["seller_sku"] == seller_sku), None)
    return result


@router.post("/actions")
def save_action(payload: ActionInput, user=Depends(access), db: Session = Depends(get_db)):
    if not s.START <= s.today() <= s.END:
        raise HTTPException(409, "观察期外措施记录只读")
    if not s.START <= payload.executed_on <= min(s.today(), s.END) or payload.review_on < payload.executed_on:
        raise HTTPException(422, "执行日期须在已到达的观察期内，复盘日期不能早于执行日期")
    if payload.status in {"有效", "无效"} and not payload.result.strip():
        raise HTTPException(422, "判定措施效果时必须填写实际结果")
    data = payload.model_dump(mode="json", exclude={"request_id", "record_key", "revision"})
    key = str(payload.record_key or uuid4())
    try:
        old = latest(db, key)
        if old and old.kind != "action":
            raise HTTPException(422, "记录类型不匹配")
        
        if old:
            first = db.query(ImprovementRecord).filter_by(project=s.PROJECT, record_key=key, revision=1).first()
            if first.author_id != user.id and not can_review(user):
                raise HTTPException(403, "只能更新本人创建的措施")
        report = load_report("current")
        evidence = evidence_for(report, payload.seller_sku)
        if payload.seller_sku and evidence.get("product") is None:
            baseline = load_report("baseline")
            if not any(p["seller_sku"]==payload.seller_sku for p in baseline["products"]):
                raise HTTPException(422, "该MSKU不在本期或基线明细中；可留空记录店铺级措施")
            evidence["baseline"] = evidence_for(baseline, payload.seller_sku)
        return append_record(db, user, "action", key, payload.revision, payload.request_id, data,
                             evidence)
    except SQLAlchemyError:
        unavailable(db)


@router.post("/reviews")
def save_review(payload: ReviewInput, user=Depends(access), db: Session = Depends(get_db)):
    if not can_review(user):
        raise HTTPException(403, "每周复盘由演示人员018或管理员记录")
    report = load_report(f"week{payload.week}")
    if report["state"] != "available":
        raise HTTPException(409, "该周尚无可核验的经营数据，暂不能形成复盘快照")
    cumulative = load_report("current")
    data = payload.model_dump(mode="json", exclude={"request_id", "revision"})
    evidence = {"week": evidence_for(report), "cumulative": evidence_for(cumulative),
                "partial": report["end"] < str(min(s.START+timedelta(days=payload.week*7-1),s.END))}
    try:
        return append_record(db, user, "review", f"week{payload.week}", payload.revision,
                             payload.request_id, data, evidence)
    except SQLAlchemyError:
        unavailable(db)
