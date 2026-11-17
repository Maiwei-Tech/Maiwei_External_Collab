"""Narrow warehouse reply endpoints; procurement editing permissions stay separate."""
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from sqlalchemy.exc import IntegrityError
from . import handoffs
from .handoff_schemas import WarehouseHandoffAction

router = APIRouter()


def _call(db, fn, *args, **kwargs):
    try:
        return fn(db, *args, **kwargs)
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except handoffs.HandoffConflict as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "此凭据已被使用，请先核对原请求回执") from exc


def schedule_ops(background_tasks, message):
    if message is not None:
        from purchase_warehouse.urgency.notify import push_ops_message
        background_tasks.add_task(push_ops_message, message.id)


@router.get("/warehouse-opinions/list")
def warehouse_opinions(q: str = "", limit: int = Query(50, ge=1, le=50),
                       db=Depends(get_db), user: User = Depends(get_current_active_user)):
    return _call(db, handoffs.queue, user, q=q, limit=limit)


@router.get("/warehouse-opinions/assignees")
def warehouse_assignees(q: str = "", db=Depends(get_db), user: User = Depends(get_current_active_user)):
    return _call(db, handoffs.assignees, user, q=q)


@router.get("/resolutions/{resolution_id}/warehouse")
def warehouse_context(resolution_id: int, db=Depends(get_db), user: User = Depends(get_current_active_user)):
    return _call(db, handoffs.context, resolution_id, user)


@router.post("/resolutions/{resolution_id}/warehouse/actions")
def warehouse_action(resolution_id: int, req: WarehouseHandoffAction, background_tasks: BackgroundTasks,
                     db=Depends(get_db), user: User = Depends(get_current_active_user)):
    receipt, message = _call(db, handoffs.act, resolution_id, req, user)
    db.commit()
    schedule_ops(background_tasks, message)
    
    if req.domain == "return" or req.action in ("undo", "correct"):
        from .return_cards import refresh_return_cards_async
        background_tasks.add_task(refresh_return_cards_async, resolution_id)
    return receipt


@router.get("/resolutions/{resolution_id}/warehouse/requests/{request_id}")
def warehouse_request(resolution_id: int, request_id: UUID, db=Depends(get_db),
                      user: User = Depends(get_current_active_user)):
    return _call(db, handoffs.request_status, resolution_id, request_id, user)
