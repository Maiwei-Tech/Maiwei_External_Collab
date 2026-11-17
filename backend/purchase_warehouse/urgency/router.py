import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_any_menu, require_menu
from . import assignment_notify, assignment_service, service
from .assignment_router import router as assignment_router
from .progress_router import router as progress_router
from .schemas import MarkRequest, StatusRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/purchase-warehouse/urgency", tags=["采购单加急"])
manage = APIRouter(dependencies=[Depends(require_menu("warehouse_admin"))])
read = APIRouter(dependencies=[Depends(require_any_menu(
    "warehouse", "warehouse_qc", "warehouse_inbound", "warehouse_admin"))])


@manage.get("/orders")
def search_orders(q: str = Query(min_length=2, max_length=80),
                  offset: int = Query(0, ge=0, le=10000),
                  db: Session = Depends(get_db)):
    if len(q.strip()) < 2:
        raise HTTPException(400, "请输入至少两个字符")
    try:
        result = service.search(db, q.strip(), offset)
        flags = [r["urgency"] for r in result["rows"] if r.get("urgency")]
        assignments = assignment_service.summaries(db, "po", [r["id"] for r in flags])
        for flag in flags:
            flag["assignment"] = assignments[flag["id"]]
        return result
    except Exception:
        logger.exception("po_urgency.search.failed")
        raise HTTPException(503, "采购数据暂时读取失败，请稍后重试")


@manage.get("/flags")
def list_flags(active_only: bool = True, offset: int = Query(0, ge=0),
               db: Session = Depends(get_db)):
    rows = service.list_flags(db, active_only=active_only, offset=offset, limit=51)
    assignments = assignment_service.summaries(db, "po", [r["id"] for r in rows])
    return {"rows": [{**r, "assignment": assignments[r["id"]]} for r in rows]}


@manage.post("/flags")
def mark(req: MarkRequest, background_tasks: BackgroundTasks,
         db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    notifications = []

    def save(event):
        rows, created = service.mark(db, req.orders, req.reason, user)
        for flag in created:
            assignment, message_id = assignment_service.initialize(
                db, "po", flag.id, req.assignee_id, user, parent_request=event.request_id)
            if message_id:
                notifications.append((message_id, assignment.id))
        assignments = assignment_service.summaries(db, "po", [r["id"] for r in rows])
        return {"rows": [{**r, "assignment": assignments[r["id"]]} for r in rows],
                "created": len(created), "notification_count": len(notifications),
                "notification_failed": any(a["notification_state"] == "failed" for a in assignments.values())}

    try:
        result, replayed = assignment_service.run_request(
            db, req.request_id, req.model_dump(mode="json", exclude={"request_id"}), user, "mark_po", save)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    except Exception:
        db.rollback()
        logger.exception("po_urgency.mark.failed")
        raise HTTPException(503, "保存结果未确认，请先核对本次请求结果")
    for message_id, assignment_id in notifications:
        background_tasks.add_task(assignment_notify.deliver, message_id, assignment_id)
    return {**result, "replayed": replayed}


@manage.delete("/flags/{flag_id}")
def cancel(flag_id: int, db: Session = Depends(get_db),
           user=Depends(get_current_active_user)):
    try:
        result = service.cancel(db, flag_id, user)
        db.commit()
        return result
    except ValueError as exc:
        db.rollback()
        raise HTTPException(404, str(exc))


@read.post("/status")
def status(req: StatusRequest, db: Session = Depends(get_db)):
    return service.status(db, package_ids=req.package_ids, unit_ids=req.unit_ids,
                          order_sns=req.order_sns)


router.include_router(manage)
router.include_router(read)
router.include_router(assignment_router)
router.include_router(progress_router)
