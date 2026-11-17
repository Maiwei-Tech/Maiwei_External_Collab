import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_any_menu
from . import assignment_notify, assignment_service as service
from .schemas import AssignmentRequest

router = APIRouter(dependencies=[Depends(require_any_menu("warehouse_qc", "warehouse_admin"))])
logger = logging.getLogger(__name__)
Kind = Literal["package", "po"]


@router.get("/people")
def people(q: str = Query("", max_length=80), offset: int = Query(0, ge=0, le=10000),
           db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    from purchase_warehouse.qc.urgent_notify import _feishu_checker

    result = service.people(db, q, offset)
    result["current_user_id"] = user.id
    db.rollback()  
    check = _feishu_checker()
    for row in result["rows"]:
        row["feishu_ok"] = check(row.pop("username"))
    return result


@router.get("/assignments")
def assignments(view: Literal["assigned", "created", "all"] = "assigned",
                offset: int = Query(0, ge=0, le=10000), db: Session = Depends(get_db),
                user=Depends(get_current_active_user)):
    return service.list_work(db, user, view, offset)


@router.get("/work/{kind}/{source_id}")
def context(kind: Kind, source_id: int, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    return service.context(db, kind, source_id, user)


@router.get("/work-requests/{request_id}")
def receipt(request_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    result = service.request_receipt(db, request_id, user)
    return {"found": result is not None, "result": result}


@router.post("/work/{kind}/{source_id}")
def mutate(kind: Kind, source_id: int, req: AssignmentRequest, background_tasks: BackgroundTasks,
           db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        result, notifications = service.mutate(db, kind, source_id, req, user)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("urgency.assignment.save_failed")
        raise HTTPException(503, "保存结果未确认，请先核对本次请求结果")
    for message_id, assignment_id in notifications:
        background_tasks.add_task(assignment_notify.deliver, message_id, assignment_id)
    return result
