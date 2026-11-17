"""Private immutable evidence; bytes never exposed by static paths."""
from io import BytesIO
import hashlib
import json
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import Text, cast
from sqlalchemy.orm import Session, defer
from auth.dependencies import get_current_active_user
from database import get_db
from .acl import get_profile, has_capability, can_record
from .expense_models import Attachment

router = APIRouter()
MAX_BYTES = 10 * 1024 * 1024
MIMES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def event_capabilities(db, event, profile):
    """Corrections retain the confidentiality of their source evidence."""
    from .models import LifecycleEvent
    required, seen = set(), set()
    while event is not None:
        if event.id in seen or len(seen) >= 100 or event.profile_id != profile.id:
            raise HTTPException(404, "凭证不存在或无权访问")
        seen.add(event.id)
        if event.type == "AD_CHANGED":
            required.add("ads")
        if event.type == "STOP_ITEM":
            payload = event.payload or {}
            funds = payload.get("kind") == "FUNDS" or any(
                item.get("id") == payload.get("item_id") and item.get("kind") == "FUNDS"
                for item in profile.stop_items or []
            )
            if funds:
                required.add("finance")
        if not event.corrects_id:
            break
        event = db.get(LifecycleEvent, event.corrects_id)
        if event is None:
            raise HTTPException(404, "凭证不存在或无权访问")
    return required


def require_evidence_capabilities(user, required):
    if any(not has_capability(user, capability) for capability in required):
        raise HTTPException(404, "凭证不存在或无权访问")


def authorize_object(db, user, kind, object_id, *, write=False, version=None):
    from .models import LifecycleEvent, NurtureDay, BenefitRecord, BenefitProfile
    required = set()
    if kind == "approval_archive":
        from .archive_models import ApprovalArchive
        from .approval_archive import require_full_access
        row = db.get(ApprovalArchive, object_id)
        if row is None or write:
            raise HTTPException(404, "审批凭证不存在或不可修改")
        require_full_access(db, user, row)
        return row
    if kind == "expense":
        from .expenses import expense_for, ensure_editable
        row = expense_for(db, user, object_id, edit=write)
        if write:
            ensure_editable(row, version)
        return row
    if kind == "profile":
        row = profile = get_profile(db, user, object_id, lock=write)
    elif kind in {"event", "nurture_day"}:
        model = LifecycleEvent if kind == "event" else NurtureDay
        row = db.query(model).filter_by(id=object_id).first()
        if row is None or not row.profile_id:
            raise HTTPException(404, "凭证归属对象不存在")
        profile = get_profile(db, user, row.profile_id, lock=write)
        if kind == "event":
            required = event_capabilities(db, row, profile)
            require_evidence_capabilities(user, required)
        if write and kind == "event" and row.evidence_status == "VERIFIED":
            raise HTTPException(409, "已核验事件不可追加替换凭证，请创建更正事件")
    elif kind == "benefit":
        row = db.get(BenefitRecord, object_id)
        if row is None:
            raise HTTPException(404, "凭证归属对象不存在")
        if row.scope == "SELLER":
            from .service import full_benefit_access
            if not full_benefit_access(db, user, row):
                raise HTTPException(404, "无权访问账号范围权益凭证")
        links = db.query(BenefitProfile).filter_by(benefit_id=row.id).all()
        ids = {link.profile_id for link in links}
        if row.profile_id:
            ids.add(row.profile_id)
        if not ids or (row.scope == "SELLER" and not (has_capability(user, "manage") or has_capability(user, "finance"))):
            raise HTTPException(404, "无权访问账号范围权益凭证")
        profiles = [get_profile(db, user, i, lock=write) for i in sorted(ids)]
        profile = profiles[0]
    else:
        raise HTTPException(422, "不支持的凭证归属类型")
    if write:
        managed = has_capability(user, "manage") or (
            has_capability(user, "finance") and (kind in {"profile", "benefit"} or "finance" in required)
        )
        own = can_record(user, profile)
        if not managed and not own:
            raise HTTPException(403, "仅负责人或授权核验人员可登记凭证")
        if version is not None and hasattr(row, "version") and row.version != version:
            raise HTTPException(409, "归属对象已变化，请刷新后重试")
    return row


def authorize_attachment(db, user, attachment):
    """A profile upload is private until referenced; restricted references always win."""
    from .models import LifecycleEvent
    owner = authorize_object(db, user, attachment.object_type, attachment.object_id)
    if attachment.object_type != "profile":
        return
    
    
    matches = db.query(LifecycleEvent).filter(
        LifecycleEvent.profile_id == owner.id,
        cast(LifecycleEvent.evidence, Text).contains(json.dumps(attachment.id), autoescape=True),
    ).all()
    referenced, required = False, set()
    for event in matches:
        if attachment.id in (event.evidence or []):
            referenced = True
            required.update(event_capabilities(db, event, owner))
    for item in owner.stop_items or []:
        if attachment.id in (item.get("evidence") or []):
            referenced = True
            if item.get("kind") == "FUNDS":
                required.add("finance")
    from .coverage_models import CoverageReview
    reviews = db.query(CoverageReview).filter(CoverageReview.profile_id == owner.id,
        cast(CoverageReview.evidence, Text).contains(json.dumps(attachment.id), autoescape=True)).all()
    for review in reviews:
        if attachment.id in review.evidence:
            referenced = True
            if review.domain in {'sp_ads', 'sb_ads', 'sd_ads'}:
                required.add('ads')
    require_evidence_capabilities(user, required)
    if not referenced and attachment.created_by != user.id and not has_capability(user, "manage"):
        raise HTTPException(404, "凭证不存在或无权访问")


def validate_attachments(db, user, ids, object_type, object_id):
    if not isinstance(ids, list) or len(ids) > 5 or any(not isinstance(i, str) for i in ids) or len(ids) != len(set(ids)):
        raise HTTPException(422, "每次最多引用5个不同的凭证")
    authorize_object(db, user, object_type, object_id)
    rows = db.query(Attachment).options(defer(Attachment.data)).filter(Attachment.id.in_(ids)).all() if ids else []
    if len(rows) != len(ids) or any(a.object_type != object_type or a.object_id != object_id for a in rows):
        raise HTTPException(422, "凭证不存在或不属于当前对象")
    for row in rows:
        authorize_attachment(db, user, row)
    return rows


def validate_file(name, data):
    name = PurePosixPath((name or "").replace("\\", "/")).name
    ext = PurePosixPath(name).suffix.lower()
    if not name or len(name) > 255 or any(ord(c) < 32 for c in name) or ext not in MIMES:
        raise HTTPException(422, "仅支持PDF、JPEG、PNG和XLSX附件")
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(422, "附件不能为空，且单个不能超过10MB")
    valid = False
    if ext == ".pdf":
        valid = data.startswith(b"%PDF-") and b"%%EOF" in data[-8192:]
    elif ext in {".png", ".jpg", ".jpeg"}:
        try:
            from PIL import Image
            with Image.open(BytesIO(data)) as picture:
                valid = picture.format == ("PNG" if ext == ".png" else "JPEG") and picture.width * picture.height <= 40_000_000
                picture.verify()
        except (ValueError, OSError, SyntaxError):
            valid = False
    else:
        try:
            with ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
                valid = {"[Content_Types].xml", "xl/workbook.xml"} <= names and not any(n.lower().endswith("vbaproject.bin") for n in names)
                valid = valid and sum(i.file_size for i in archive.infolist()) <= 100 * 1024 * 1024
        except (BadZipFile, OSError):
            valid = False
    if not valid:
        raise HTTPException(422, "附件实际内容与格式不符或文件已损坏")
    return name, MIMES[ext]


async def save_file(db, user, kind, object_id, version, upload):
    authorize_object(db, user, kind, object_id, write=True, version=version)
    if db.query(Attachment.id).filter_by(object_type=kind, object_id=object_id).count() >= 5 and kind != "profile":
        raise HTTPException(422, "该对象最多保留5个附件")
    data = await upload.read(MAX_BYTES + 1)
    name, mime = validate_file(upload.filename, data)
    row = Attachment(object_type=kind, object_id=object_id, created_by=user.id,
                     name=name, mime=mime, size=len(data), sha256=hashlib.sha256(data).hexdigest(), data=data)
    db.add(row)
    db.flush()
    return row


@router.post("/attachments")
async def upload_evidence(object_type: str = Form(...), object_id: str = Form(...), version: int = Form(...),
                          file: UploadFile = File(...), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    from .expenses import commit, file_info
    if object_type == "expense":
        raise HTTPException(422, "费用附件请使用申请内的上传入口")
    row = await save_file(db, user, object_type, object_id, version, file)
    commit(db)
    return file_info(row)


@router.get("/attachments/{attachment_id}/download")
def download(attachment_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = db.query(Attachment).options(defer(Attachment.data)).filter_by(id=attachment_id).first()
    if row is None:
        raise HTTPException(404, "凭证不存在或无权访问")
    authorize_attachment(db, user, row)
    if hashlib.sha256(row.data).hexdigest() != row.sha256:
        raise HTTPException(409, "留档凭证校验失败")
    return Response(row.data, media_type=row.mime,
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row.name, safe=""),
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
