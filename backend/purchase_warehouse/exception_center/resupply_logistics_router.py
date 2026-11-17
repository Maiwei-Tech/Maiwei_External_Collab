"""Dedicated logistics API; no notification or physical workflow side effects."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from auth.dependencies import get_current_active_user
from database import get_db
from . import resupply_logistics as service
from .resupply_logistics_schemas import ResupplyLogisticsAction

router = APIRouter()


def _call(db, fn, *args):
    try:
        return fn(db, *args)
    except PermissionError as error:
        db.rollback()
        raise HTTPException(403, str(error))
    except LookupError as error:
        db.rollback()
        raise HTTPException(404, str(error))
    except service.LogisticsConflict as error:
        db.rollback()
        raise HTTPException(409, str(error))
    except ValueError as error:
        db.rollback()
        raise HTTPException(400, str(error))


@router.get("/resolutions/{resolution_id}/resupply-logistics")
def context(resolution_id: int, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, service.context, resolution_id, user)


@router.post("/resolutions/{resolution_id}/resupply-logistics/actions")
def action(resolution_id: int, req: ResupplyLogisticsAction, db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, service.act, resolution_id, req, user)
    db.commit()
    return result


@router.get("/resolutions/{resolution_id}/resupply-logistics/requests/{request_id}")
def request_status(resolution_id: int, request_id: UUID, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, service.request_status, resolution_id, request_id, user)
