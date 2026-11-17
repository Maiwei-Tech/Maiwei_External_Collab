"""QC-only work actions; never grant procurement decision permissions."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from uuid import UUID

from auth.dependencies import get_current_active_user
from database import get_db
from . import resupply_work as work
from .resupply_schemas import ResupplyMaterialAction, ResupplyWorkAction

router = APIRouter()


def _call(db, fn, *args):
    try:
        return fn(db, *args)
    except (ValueError, LookupError, PermissionError, IntegrityError) as exc:
        db.rollback()
        code = 409 if isinstance(exc, (work.ResupplyConflict, IntegrityError)) else (
            404 if isinstance(exc, LookupError) else 403 if isinstance(exc, PermissionError) else 400)
        detail = "本批关联或凭据已被使用，请重新核对原结果" if isinstance(exc, IntegrityError) else str(exc)
        raise HTTPException(code, detail) from exc


@router.get("/resupply/{resolution_id}")
def context(resolution_id: int, package_id: int | None = Query(None, gt=0),
            db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, work.context, resolution_id, user, package_id)


@router.post("/resupply/{resolution_id}/actions")
def action(resolution_id: int, value: ResupplyWorkAction,
           db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, work.act, resolution_id, value, user)
    db.commit()
    return result


@router.get("/units/{unit_id}/resupply-materials")
def materials(unit_id: int, db=Depends(get_db), user=Depends(get_current_active_user)):
    return _call(db, work.materials_context, unit_id, user)


@router.post("/units/{unit_id}/resupply-materials")
def save_material(unit_id: int, value: ResupplyMaterialAction,
                  db=Depends(get_db), user=Depends(get_current_active_user)):
    result = _call(db, work.material_act, unit_id, value, user)
    db.commit()
    return result


@router.get("/resupply-requests/{kind}/{identity}/{request_id}")
def request_status(kind: str, identity: int, request_id: UUID,
                   db=Depends(get_db), user=Depends(get_current_active_user)):
    if kind not in ("unit", "resolution"):
        raise HTTPException(404, "操作不存在")
    return _call(db, work.request_status, f"{kind}:{identity}", request_id, user)
