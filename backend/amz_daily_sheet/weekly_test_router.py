"""单店试跑管理API；HTTP请求不取数、不调用Amazon、不发送飞书。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from .schemas import WeeklyTestRunRequest
from .service import get_business_engine
from . import weekly_test_run as service

router = APIRouter(prefix="/weekly-test-runs", dependencies=[Depends(require_admin)])


@router.get("/options")
def options(db: Session = Depends(get_db)):
    from .models import AmzDailySheetShop
    from scheduler_admin.models import SchedulerJobRunLog
    try:
        with get_business_engine().connect() as conn:
            recipients = [dict(r) for r in conn.execute(text(
                "SELECT `用户 ID` AS user_id, MIN(TRIM(`姓名`)) AS name FROM user_ids "
                "WHERE `用户 ID` IS NOT NULL AND TRIM(`用户 ID`) <> '' "
                "GROUP BY `用户 ID` HAVING COUNT(*)=1 AND MIN(TRIM(`账号状态`))='正常' "
                "AND MIN(TRIM(`姓名`)) <> '' ORDER BY name"
            )).mappings()]
    except SQLAlchemyError:
        raise HTTPException(503, "飞书人员目录暂不可读取，请稍后重试") from None
    runs = db.query(SchedulerJobRunLog).filter(
        SchedulerJobRunLog.job_id == service.SCAN_JOB,
        SchedulerJobRunLog.details_json.contains(service.KIND),
    ).order_by(SchedulerJobRunLog.id.desc()).limit(20).all()
    keys = ("run_id", "shop", "week_start", "recipient", "stage", "message", "status")
    return {"shops": [s.shop_name for s in db.query(AmzDailySheetShop).filter_by(enabled=True).order_by(AmzDailySheetShop.shop_name)],
            "recipients": recipients,
            "runs": [{k: service.public(r).get(k) for k in keys} for r in runs if service.details(r).get("kind") == service.KIND]}


@router.post("", status_code=202)
def create(payload: WeeklyTestRunRequest, db: Session = Depends(get_db),
           user: User = Depends(require_admin)):
    try:
        with get_business_engine().connect() as conn:
            row = service.enqueue(db, conn, payload.shop, payload.recipient_user_id,
                                  user.full_name or user.username)
        return service.public(row)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from None


@router.get("/{run_id}")
def read(run_id: int, db: Session = Depends(get_db)):
    try:
        return service.public(service.get_run(db, run_id))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None


@router.post("/{run_id}/send", status_code=202)
def send(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return service.public(service.request_send(db, run_id, user.full_name or user.username))
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None


@router.post("/{run_id}/retry", status_code=202)
def retry(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return service.public(service.retry_collection(db, run_id, user.full_name or user.username))
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None
