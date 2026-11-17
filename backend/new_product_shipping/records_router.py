"""Creation history is private to its maker; strict administrators can read all."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, undefer

from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu
from . import creation_records as records
from .tracking_models import ShippingTrackBatch as Batch


router = APIRouter(prefix="/api/new-product-shipping/records", tags=["发货计划制作记录"])
permission = require_any_menu("amz", "amz_merchandising", "amz_restock_workbench")


def visible(db, user):
    query = db.query(Batch).options(undefer(Batch.creation_record)).filter(Batch.sid == records.RECORD_SID)
    return query if is_admin(user) else query.filter(Batch.owner_id == user.id)


def get_record(db, user, record_id):
    try:
        if not records.ready(db):
            raise HTTPException(503, records.UNAVAILABLE)
        batch = visible(db, user).filter(Batch.id == record_id).first()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, records.UNAVAILABLE) from None
    if batch is None:
        raise HTTPException(404, "制作记录不存在或不在你的可见范围内")
    return batch


@router.get("")
def listing(offset: int = Query(default=0, ge=0, le=1000000), limit: int = Query(default=20, ge=1, le=100),
            user: User = Depends(permission), db: Session = Depends(get_db)):
    scope = "all" if is_admin(user) else "mine"
    try:
        if records.ready(db):
            query = visible(db, user)
            total = query.count()
            batches = query.order_by(Batch.created_at.desc(), Batch.id.desc()).offset(offset).limit(limit).all()
            return {"ready": True, "scope": scope, "total": total,
                    "items": [records.serialize(batch) for batch in batches]}
    except SQLAlchemyError:
        db.rollback()
    return {"ready": False, "scope": scope, "total": 0, "items": [], "message": records.UNAVAILABLE}


@router.get("/{record_id}")
def detail(record_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    return records.serialize(get_record(db, user, record_id), detail=True)


@router.get("/{record_id}/download")
def download(record_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    batch = get_record(db, user, record_id)
    if batch.creation_record["status"] != "completed" or batch.draft_file is None:
        raise HTTPException(409, "本次制作尚未生成可下载文件，请重新预览分票并下载")
    return Response(batch.draft_file, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(batch.creation_record['filename'])}",
                             "Cache-Control": "no-store", "X-Shipping-Record-Id": str(batch.id)})
