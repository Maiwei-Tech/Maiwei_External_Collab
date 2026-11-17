from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db
from portal.menu_access import require_any_menu
from warehouse_storage_fees import availability, service, source
from warehouse_storage_fees.export import export_workbook
from warehouse_storage_fees.models import FeeReview, FeeRun
from warehouse_storage_fees.schemas import ReportInput, ReviewInput, SettingsInput

require_user = require_any_menu(service.VIEW_MENU, service.MANAGE_MENU)
router = APIRouter(prefix="/api/warehouse-storage-fees", tags=["超期留仓费用"],
                   dependencies=[Depends(availability.require_enabled)], include_in_schema=availability.ENABLED)


def module_db(response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        db.query(FeeRun.id).limit(0).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "超期留仓费用模块尚未完成部署迁移或数据库暂不可用") from None
    return db


@router.get("/context")
def context(db=Depends(module_db), user=Depends(require_user)):
    return service.context(db, user)


@router.get("/warehouses")
def warehouses(db=Depends(module_db), user=Depends(require_user)):
    service.require_manager(user, db)
    db.close()
    try:
        return source.Reader().warehouses()
    except source.SourceError as exc:
        raise HTTPException(503, str(exc)) from None


@router.put("/settings")
def settings(payload: SettingsInput, db=Depends(module_db), user=Depends(require_user)):
    service.require_manager(user, db)
    db.close()  
    try:
        options = source.Reader().warehouses()
    except source.SourceError as exc:
        raise HTTPException(503, str(exc)) from None
    return service.save_settings(db, payload, options, user)


@router.get("/reports")
def reports(month: date | None = None, db=Depends(module_db), user=Depends(require_user)):
    return service.list_reports(db, month)


@router.post("/reports")
def create(payload: ReportInput, background_tasks: BackgroundTasks, db=Depends(module_db), user=Depends(require_user)):
    service.require_manager(user, db)
    result, created = service.create_report(db, payload.month, payload.request_id, user.id)
    db.close()
    if created:
        background_tasks.add_task(service.process_report, result["id"])
    return result


def filters(keyword: str = Query("", max_length=100), wid: str = Query("", max_length=30),
            owner_id: int | None = Query(None, gt=0), state: Literal["", "pending", "unapproved"] = ""):
    return dict(keyword=keyword.strip(), wid=wid, owner_id=owner_id, state=state)


@router.get("/reports/{run_id}")
def detail(run_id: int, selected=Depends(filters), db=Depends(module_db), user=Depends(require_user)):
    return service.get_report(db, run_id, service.owner_scope(user, db), **selected)


@router.get("/reports/{run_id}/export")
def export(run_id: int, selected=Depends(filters), db=Depends(module_db), user=Depends(require_user)):
    report = service.get_report(db, run_id, service.owner_scope(user, db), **selected)
    return Response(export_workbook(report), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Cache-Control": "private, no-store",
                             "Content-Disposition": f'attachment; filename="warehouse-storage-fees-{report["month"][:7]}-{run_id}.xlsx"'})


@router.get("/reviews/{key}")
def latest_review(key: str, db=Depends(module_db), user=Depends(require_user)):
    service.require_manager(user, db)
    review = db.query(FeeReview).filter_by(batch_key=key).order_by(FeeReview.revision.desc()).first()
    return {**review.payload, "revision": review.revision} if review else None


@router.post("/reviews/{key}")
def review(key: str, payload: ReviewInput, db=Depends(module_db), user=Depends(require_user)):
    service.require_manager(user, db)
    return service.save_review(db, key, payload, user)
