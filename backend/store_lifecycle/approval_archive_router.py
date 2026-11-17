"""Original submitted content is accessible only to its scoped original owner."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder

from auth.dependencies import get_current_active_user
from database import get_db
from .archive_models import ApprovalArchive, ApprovalReceipt
from .approval_archive import attachment_metadata, require_full_access
from .approval_sync import metadata

router = APIRouter()


@router.get("/approval-archives/{archive_id}")
def archive_detail(archive_id: str, user=Depends(get_current_active_user), db=Depends(get_db)):
    row = db.get(ApprovalArchive, archive_id)
    if row is None:
        raise HTTPException(404, "审批留档不存在或不可访问")
    require_full_access(db, user, row)
    receipts = db.query(ApprovalReceipt.id, ApprovalReceipt.status, ApprovalReceipt.received_at).filter_by(
        archive_id=row.id).order_by(ApprovalReceipt.received_at, ApprovalReceipt.id).all()
    content = {"id": row.id, "flow_type": row.flow, "instance_code": row.instance_code,
               "input_payload": row.input_payload, "form_snapshot": row.form_snapshot,
               "raw_data": row.raw_data, "status": row.status, "attachments": attachment_metadata(db, row),
               "attachment_sync_status": row.attachment_sync_status, "attachment_error": row.attachment_error,
               "receipts": [{"id": rid, "status": status, "received_at": received} for rid, status, received in receipts],
               **metadata(row)}
    return JSONResponse(jsonable_encoder(content), headers={"Cache-Control": "no-store"})
