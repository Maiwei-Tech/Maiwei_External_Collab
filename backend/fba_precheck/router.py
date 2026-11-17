from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session, load_only, selectinload

from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from database import get_db
from fba_inbound.plan_parser import FbaPlanValidationError
from fba_inbound.shop_auth import FbaShopAuthError, fetch_shop_auth
from fba_precheck.plan import parse_plan
from fba_precheck import records
from fba_precheck.models import PrecheckRecord
from fba_precheck.schemas import (
    BATCH_SIZE, MAX_FILE_BYTES, MAX_ITEMS, TOOL_ROUTE, BatchRequest, BatchResponse, PlanPreview,
    PlanItem, RecordBatch, RecordCheckRequest, RecordDetail, RecordList,
)
from fba_precheck.service import check_batch
from listing.db import get_db_engine
from portal.acl import user_can_see
from portal.models import Tool
from stores.acl import get_user_visible_stores


def require_access(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if is_admin(user):
        return user
    tools = db.query(Tool).options(selectinload(Tool.departments), selectinload(Tool.users)).filter(
        Tool.route == TOOL_ROUTE, Tool.open_mode == "internal",
    ).all()
    if not any(user_can_see(user, tool.departments, tool.users) for tool in tools):
        raise HTTPException(403, "无 FBA 发货前检查权限，请联系管理员在工具管理中授权")
    return user


router = APIRouter(prefix="/api/fba-precheck", tags=["FBA 发货前检查"])


def _stores(user, db):
    return [store for store in get_user_visible_stores(user, db) if (store.platform or "").lower() == "amazon"]


def _store(user, db, *, store_id=None, name=None):
    matches = [store for store in _stores(user, db)
               if (store.id == store_id if store_id is not None else store.name == name)]
    if len(matches) != 1:
        raise HTTPException(403, "无权检查该店铺，请核对发货店铺和店铺授权")
    return matches[0]


@router.get("/meta")
def meta(user=Depends(require_access)):
    return {"max_file_bytes": MAX_FILE_BYTES, "max_items": MAX_ITEMS, "batch_size": BATCH_SIZE}


@router.post("/preview", response_model=RecordDetail)
def preview(file: UploadFile = File(...), user=Depends(require_access), db: Session = Depends(get_db)):
    content = file.file.read(MAX_FILE_BYTES + 1)
    try:
        shop, items, skipped = parse_plan(content, file.filename or "")
    except FbaPlanValidationError as error:
        raise HTTPException(422, str(error)) from None
    store = _store(user, db, name=shop)
    plan = PlanPreview(store_id=store.id, shop_name=store.name, items=items, skipped_zero=skipped)
    return records.get_or_create(db, user.id, plan, file.filename or "计划表")


def _record(user, db, record_id):
    
    record = db.query(PrecheckRecord).filter_by(id=str(record_id), user_id=user.id).first()
    if record is None:
        raise HTTPException(404, "查询记录不存在或无权查看")
    _store(user, db, store_id=record.store_id)
    return record


@router.get("/records", response_model=RecordList)
def list_records(page: int = Query(1, ge=1), user=Depends(require_access), db: Session = Depends(get_db)):
    store_ids = [store.id for store in _stores(user, db)]
    query = db.query(PrecheckRecord).filter(
        PrecheckRecord.user_id == user.id, PrecheckRecord.store_id.in_(store_ids),
    )
    total = query.count()
    rows = query.options(load_only(
        PrecheckRecord.id, PrecheckRecord.store_id, PrecheckRecord.shop_name, PrecheckRecord.file_name,
        PrecheckRecord.total_rows, PrecheckRecord.checked_rows, PrecheckRecord.completed_rows,
        PrecheckRecord.created_at, PrecheckRecord.updated_at, PrecheckRecord.last_checked_at,
        PrecheckRecord.lease_token, PrecheckRecord.lease_until,
    )).order_by(PrecheckRecord.updated_at.desc(), PrecheckRecord.id.desc()).offset((page - 1) * 20).limit(20).all()
    return RecordList(items=[records.summary(row) for row in rows], total=total)


@router.get("/records/{record_id}", response_model=RecordDetail)
def get_record(record_id: UUID, user=Depends(require_access), db: Session = Depends(get_db)):
    return records.detail(_record(user, db, record_id))


@router.post("/records/{record_id}/check", response_model=RecordBatch)
def check_record(record_id: UUID, request: RecordCheckRequest,
                 user=Depends(require_access), db: Session = Depends(get_db)):
    record = _record(user, db, record_id)
    record_id, shop_name = record.id, record.shop_name
    if _store(user, db, store_id=record.store_id).name != shop_name:
        raise HTTPException(409, "店铺信息已变更，请重新上传计划表后查询")
    items = {item["row_number"]: PlanItem.model_validate(item) for item in record.plan_json["items"]}
    if any(row not in items for row in request.row_numbers):
        raise HTTPException(422, "所选商品行不属于该查询记录")
    token, rows = records.claim(db, record_id, request.row_numbers, refresh=request.refresh)
    if not rows:
        return records.finish(db, record_id, token, [], response_rows=request.row_numbers)
    
    db.close()
    try:
        auth = fetch_shop_auth(get_db_engine(), shop_name)
        if not (auth.get("seller_id") or "").strip():
            raise HTTPException(422, "该店铺的 Amazon 授权缺少卖家标识，请联系管理员核对")
        results = check_batch(auth, [items[row] for row in rows])
        response = records.finish(db, record_id, token, results, response_rows=request.row_numbers)
    except Exception as error:
        db.rollback()
        
        if db.query(PrecheckRecord.id).filter_by(id=record_id, lease_token=token).first():
            records.finish(db, record_id, token, None)
        if isinstance(error, FbaShopAuthError):
            raise HTTPException(422, str(error)) from None
        raise
    return response


@router.post("/check", response_model=BatchResponse)
def run_check(request: BatchRequest, user=Depends(require_access), db: Session = Depends(get_db)):
    store = _store(user, db, store_id=request.store_id)
    shop_name = store.name
    
    db.close()
    try:
        auth = fetch_shop_auth(get_db_engine(), shop_name)
    except FbaShopAuthError as error:
        raise HTTPException(422, str(error)) from None
    if not (auth.get("seller_id") or "").strip():
        raise HTTPException(422, "该店铺的 Amazon 授权缺少卖家标识，请联系管理员核对")
    return BatchResponse(items=check_batch(auth, request.items))
