from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session, selectinload

from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from database import get_db
from fba_tax_upload.models import FbaTaxUpload
from fba_tax_upload.schemas import UploadHistory, UploadMeta, UploadResults
from fba_tax_upload.service import DESTINATION, MAX_FILE_BYTES, MAX_FILES, TOOL_ROUTE, save_upload
from portal.acl import user_can_see
from portal.models import Tool


def require_upload_access(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if is_admin(user):
        return user
    tools = db.query(Tool).options(selectinload(Tool.departments), selectinload(Tool.users)).filter(
        Tool.route == TOOL_ROUTE, Tool.open_mode == "internal"
    ).all()
    if not any(user_can_see(user, tool.departments, tool.users) for tool in tools):
        raise HTTPException(403, "无 FBA 税金单上传权限，请联系管理员在工具管理中授权。")
    return user


router = APIRouter(prefix="/api/fba-tax-upload", tags=["FBA 税金单上传"])


@router.get("/meta", response_model=UploadMeta)
def meta(user=Depends(require_upload_access)):
    return {"destination": DESTINATION, "max_files": MAX_FILES, "max_file_bytes": MAX_FILE_BYTES}


@router.post("/uploads", response_model=UploadResults)
def upload_files(
    files: list[UploadFile] = File(...),
    user=Depends(require_upload_access), db: Session = Depends(get_db),
):
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(422, "每批请上传 1 至 100 个 PDF。")
    return {"results": [save_upload(db, user, file) for file in files]}


@router.get("/history", response_model=UploadHistory)
def history(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    user=Depends(require_upload_access), db: Session = Depends(get_db),
):
    query = db.query(FbaTaxUpload)
    if not is_admin(user):
        query = query.filter(FbaTaxUpload.user_id == user.id)
    total = query.count()
    items = query.order_by(FbaTaxUpload.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"items": items, "total": total}