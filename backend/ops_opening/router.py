from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from ops_opening import analytics, progress_data, service, source, workbook
from ops_opening.access import get_access, roster
from ops_opening.models import OpeningPlan, OpeningPlanItem, OpeningActiveDay, OpeningPlanEvent
from ops_opening.schemas import PlanInput, PlanUpdate, VersionInput, PublishInput, ReviseInput

router = APIRouter(prefix="/api/ops-opening", tags=["开品任务"], dependencies=[Depends(get_current_active_user)])


def module_db(db: Session = Depends(get_db)):
    try:
        for model in (OpeningPlan, OpeningPlanItem, OpeningActiveDay, OpeningPlanEvent):
            db.query(model).limit(0).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, {"code": "OPS_OPENING_NOT_READY", "message": "开品任务数据库暂不可用或尚未完成迁移，请联系管理员"}) from None
    return db


def valid_week(week_start):
    if week_start.weekday() != 0:
        raise HTTPException(422, "周开始日期必须为周一")


def week_calendar(db, week_start):
    """这一周里公司日历录了例外的日子。取不到就当没录 —— 模板不该因为日历挂了下不出来。"""
    try:
        from company_calendar.models import CompanyCalendarDay

        rows = (db.query(CompanyCalendarDay)
                .filter(CompanyCalendarDay.day >= week_start,
                        CompanyCalendarDay.day <= week_start + timedelta(days=6)).all())
        return [(row.day, row.day_type) for row in rows]
    except SQLAlchemyError:
        db.rollback()
        return []


@router.get("/context")
def context(db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    access = get_access(user, db)
    return {"user_id": user.id, "can_manage": access.can_manage,
            "can_view_team": access.admin or len(access.allowed_ids) > 1,
            "employees": roster(db, access), "counting_mode": "source_sku_unverified", "timezone": "Asia/Shanghai"}


@router.get("/plans")
def plans(week_start: date | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=50),
          db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return service.list_plans(db, get_access(user, db), week_start, page, page_size)


@router.post("/plans")
def create(payload: PlanInput, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return service.create_plan(db, payload, get_access(user, db))


@router.get("/plans/{plan_id}")
def detail(plan_id: int, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    access = get_access(user, db)
    return service.serialize(*service.get_plan(db, plan_id, access), access, db)


@router.put("/plans/{plan_id}")
def save(plan_id: int, payload: PlanUpdate, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return service.save_plan(db, plan_id, payload, get_access(user, db))


@router.post("/plans/{plan_id}/preview")
def preview(plan_id: int, payload: VersionInput, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return service.preview(db, plan_id, payload.expected_version, get_access(user, db))


@router.post("/plans/{plan_id}/publish")
def publish(plan_id: int, payload: PublishInput, background_tasks: BackgroundTasks,
            db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    access = get_access(user, db)
    result = service.publish(db, plan_id, payload, access)
    
    queue_notices(background_tasks, result.get("notice"), plan_id, user.id)
    return result


def queue_notices(background_tasks, notice, plan_id, user_id):
    if notice and (notice["pending"] or any(p["status"] == "failed" for p in notice["problems"])):
        background_tasks.add_task(service.deliver_notices_background, plan_id, user_id)


@router.post("/plans/{plan_id}/notify")
def notify_again(plan_id: int, background_tasks: BackgroundTasks,
                 db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    """把还没发出去的任务书补发一遍。**不会给旧计划补建通知**，见 deliver_notices。"""
    access = get_access(user, db)
    plan, _ = service.get_plan(db, plan_id, access, write=True)
    notice = service.notify.summary(db, plan_id) if plan.state == "published" else None
    queue_notices(background_tasks, notice, plan_id, user.id)
    return {"notice": notice}


@router.post("/plans/{plan_id}/revise")
def revise(plan_id: int, payload: ReviseInput, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return service.revise(db, plan_id, payload, get_access(user, db))


@router.get("/progress")
def progress(week_start: date, scope: Literal["mine", "team"] = "mine",
             db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    valid_week(week_start)
    access = get_access(user, db)
    return progress_data.build_progress(db, access, week_start,
                                        employee_ids=None if scope == "team" else {user.id})


@router.get("/progress/{employee_id}/products")
def products(employee_id: int, work_date: date, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    access = get_access(user, db)
    if employee_id not in access.allowed_ids:
        raise HTTPException(404, "员工不在可见范围")
    monday = work_date - timedelta(days=work_date.weekday())
    people, _ = service.progress_roster(db, access, monday, employee_ids={employee_id})
    if employee_id not in people:
        raise HTTPException(404, "员工不在本周铺货开品名单")
    evidence = source.load_source_records(db, {employee_id}, monday)
    return {"items": [p for p in evidence["products"] if p["work_date"] == work_date.isoformat()],
            "source": {k: v for k, v in evidence.items() if k != "products"}}


@router.get("/analytics")
def analytics_summary(start: date, end: date, scope: Literal["mine", "team"] = "mine",
                      employee_id: int | None = None, team_name: str | None = None,
                      db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return analytics.build_analytics(db, get_access(user, db), start, end, scope=scope,
                                     employee_id=employee_id, team_name=team_name)


@router.get("/analytics/products")
def analytics_products(start: date, end: date, employee_id: int,
                       scope: Literal["mine", "team"] = "mine", team_name: str | None = None,
                       db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    return analytics.build_analytics(db, get_access(user, db), start, end, scope=scope,
                                     employee_id=employee_id, team_name=team_name, include_products=True)


@router.get("/artwork-product-progress")
def artwork_product_progress(start: date, end: date, scope: Literal["mine", "team"] = "mine",
                             db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    from ops_opening.artwork_product_progress import product_progress
    return product_progress(db, get_access(user, db), scope, start, end)


@router.get("/artwork-supply-forecast")
def artwork_supply_forecast(scope: Literal["mine", "team"] = "mine",
                           weekly_demand: int | None = Query(None, ge=1, le=10000),
                           db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    from ops_opening import artwork_supply
    return artwork_supply.forecast(db, get_access(user, db), scope, weekly_demand)


@router.post("/artwork-supply-forecast/refresh-logistics")
def refresh_artwork_logistics(week_start: date, max_queries: int = Query(ge=1, le=3),
                              scope: Literal["mine", "team"] = "mine",
                              weekly_demand: int | None = Query(None, ge=1, le=10000),
                              db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    from ops_opening import artwork_supply
    return artwork_supply.forecast(db, get_access(user, db), scope, weekly_demand,
                                  refresh_week=week_start, max_queries=max_queries)


@router.get("/template")
def template(week_start: date, db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    valid_week(week_start)
    access = get_access(user, db)
    if not access.can_manage:
        raise HTTPException(403, "没有周计划发布权限")
    data = workbook.template(roster(db, access, week_start=week_start), week_start,
                             calendar=week_calendar(db, week_start))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="opening-plan-{week_start}.xlsx"'})


@router.post("/import-preview")
def import_preview(week_start: date, file: UploadFile = File(...), db: Session = Depends(module_db), user: User = Depends(get_current_active_user)):
    valid_week(week_start)
    access = get_access(user, db)
    if not access.can_manage:
        raise HTTPException(403, "没有周计划发布权限")
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, "请选择 xlsx 工作簿")
    data = file.file.read(workbook.MAX_BYTES + 1)
    return workbook.parse(data, roster(db, access, week_start=week_start), week_start)
