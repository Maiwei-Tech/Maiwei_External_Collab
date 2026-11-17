from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db
from warehouse_payroll import service
from warehouse_payroll.access import require_payroll_user
from warehouse_payroll.models import PayrollRun
from warehouse_payroll.schemas import ReportInput

router = APIRouter(prefix="/api/warehouse-payroll", tags=["临时工工资"])


def module_db(db: Session = Depends(get_db)):
    try:
        db.query(PayrollRun.id).limit(0).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, {"code": "WAREHOUSE_PAYROLL_NOT_READY",
                                  "message": "临时工工资模块尚未完成迁移或数据库暂不可用"}) from None
    return db


@router.get("/context")
def context(response: Response, user=Depends(require_payroll_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return {**service.context(), "user_id": user.id}


@router.get("/reports")
def reports(response: Response, week_start: date | None = None, request_id: UUID | None = None,
            db: Session = Depends(module_db), user=Depends(require_payroll_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return service.list_reports(db, week_start=week_start, request_id=request_id)


@router.post("/reports")
def create(payload: ReportInput, background_tasks: BackgroundTasks, response: Response,
           db: Session = Depends(module_db), user=Depends(require_payroll_user)):
    response.headers["Cache-Control"] = "private, no-store"
    result, created = service.create_report(db, payload, user)
    
    
    db.close()
    if created:
        background_tasks.add_task(service.process_report, result["id"])
    return result


@router.get("/reports/{run_id}")
def detail(run_id: int, response: Response, db: Session = Depends(module_db), user=Depends(require_payroll_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return service.get_report(db, run_id)


@router.get("/reports/{run_id}/export")
def export(run_id: int, db: Session = Depends(module_db), user=Depends(require_payroll_user)):
    report = service.get_report(db, run_id)
    data = service.export_workbook(report)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'attachment; filename="warehouse-payroll-{report["week_start"]}.xlsx"',
    })
