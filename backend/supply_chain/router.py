import hashlib
import io
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer
from starlette.concurrency import run_in_threadpool

from auth.models import User
from database import get_db
from supply_chain import access as acl, importer, service as svc, source, notifications
from supply_chain.models import Asset, Candidate, Credit, Event, ImportBatch, Task, RegistrationJob
from supply_chain import import_batches, import_notifications, import_recovery
from supply_chain import direct_import, import_components, jingpu_import
from supply_chain import references
from supply_chain.sku import sku_key
from supply_chain.schemas import ForwardReference
from supply_chain.requirements import validate_requirements
from supply_chain.schemas import Assign, BatchAssign, CancelledProductEdit, Confirm, Defaults, DirectRegistration, ImportRowEdit, Reason, RegistrationCorrection, Requirements, Review, RiskWaiver, SaveCandidate, Submit, TransferReview, Version

def preview_read_only(request: Request):
    if "preview_user_id" in request.query_params and request.method != "GET":
        raise HTTPException(403, "员工工作台预览为只读，请返回本人工作台操作")


router = APIRouter(prefix="/api/supply-chain", tags=["供应链管理"], dependencies=[Depends(preview_read_only)])
from supply_chain.reference_review_router import router as reference_review_router
router.include_router(reference_review_router)
MAX_UPLOAD = 20 * 1024 * 1024
REFERENCE = Path(__file__).parent / "resources" / "fba-eu-20260417.pdf"
TEMPLATE = Path(__file__).parent / "resources" / "puhuo-products-v2.xlsx"
DIRECT_TEMPLATE = Path(__file__).parent / "resources" / "puhuo-products-original.xlsx"


@contextmanager
def atomic(db):
    try:
        yield
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "数据已被其他操作更新，请刷新后重试") from None
    except Exception:
        db.rollback()
        raise


def locked(tid, user, db, version):
    
    db.expire_all()
    t = acl.task_or_404(tid, user, db, lock=True)
    svc.version(t, version)
    return t


def _current_lingxing(items, db):
    
    ids = [item["id"] for item in items if item.get("workflow_version") in {2, 3} and item.get("status") == "approved"]
    verified = {}
    
    job_status = {}
    seen = set()
    if ids:
        for job in db.query(RegistrationJob).filter(RegistrationJob.task_id.in_(ids)).order_by(RegistrationJob.id.desc()):
            if job.task_id in seen:
                continue
            seen.add(job.task_id)
            job_status[job.task_id] = job.status
            check = (job.progress or {}).get("checks", {}).get("product", {})
            if check.get("status") == "passed":
                verified[job.task_id] = check.get("checked_at") or job.updated_at.isoformat()
    db.rollback()
    statuses = source.fetch_lingxing_status([item["sku"] for item in items])
    for item in items:
        item["lingxing_status"] = statuses.get(item["sku"], "unknown")
        if item["id"] in job_status:
            item["registration_status"] = job_status[item["id"]]
        if item["id"] in verified:
            item["lingxing_status"] = "uploaded"
            item["lingxing_status_source"] = "registration_readback"
            item["lingxing_verified_at"] = verified[item["id"]]
    return items


@router.get("/meta")
def meta(user=Depends(acl.access), db: Session = Depends(get_db)):
    manager = acl.manager(user, db)
    coordinator = db.get(User, acl.coordinator_id())
    members = acl.staff(db) if manager else []
    people = [u for u in members if acl.sourcing(u, db)]
    return {"user_id": user.id, "can_manage": manager, "can_import": acl.importer(user, db), "can_source": acl.sourcing(user, db),
            "can_preview_staff": acl.is_admin(user),
            "preview_staff": [{"id": u.id, "name": svc.name(u)} for u in members] if acl.is_admin(user) else [],
            "coordinator_name": svc.name(coordinator) if coordinator else "未配置",
            "staff": [{"id": u.id, "name": svc.name(u)} for u in people],
            "reference": {"title": "欧洲 FBA 费用参考（非头程报价）", "effective_date": "2026-04-17", "url": "/api/supply-chain/reference"}}


@router.get("/tasks")
def tasks(scope: str = Query("all", pattern="^(mine|created|all|review|revision|registration|references)$"), status: str = Query("", max_length=32),
          q: str = Query("", max_length=100), assignee_id: int | None = None,
          page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
          user=Depends(acl.access), db: Session = Depends(get_db), preview_user_id: int | None = None):
    if preview_user_id is not None:
        acl.preview_user(preview_user_id, user, db)
        if scope != "mine":
            raise HTTPException(422, "员工预览仅支持个人寻源任务")
    query = references.received_query(user, db) if scope == "references" else acl.query(user, db)
    if scope == "all":
        query = query.filter(Task.workflow_version != direct_import.WORKFLOW)
    if scope == "mine":
        query = query.filter(Task.assignee_id == (preview_user_id if preview_user_id is not None else user.id))
    elif scope == "created":
        query = query.filter(Task.requester_id == user.id)
    elif scope == "review":
        acl.require_importer(user, db)
        query = query.filter(acl.reviewer_filter(user.id),
                             Task.status == "pending_review", Task.assignee_id != user.id)
    elif scope == "revision":
        conditions = []
        if user.is_active and acl.importer(user, db):
            conditions.append(and_(Task.requester_id == user.id, Task.status == "needs_info"))
        if acl.sourcing(user, db):
            conditions.append(and_(Task.assignee_id == user.id, Task.status == "returned"))
        query = query.filter(or_(*conditions)) if conditions else query.filter(False)
    elif scope == "registration":
        from supply_chain.notifications import STALL_STATUSES
        acl.require_importer(user, db)
        latest = db.query(func.max(RegistrationJob.id).label("id")).group_by(RegistrationJob.task_id).subquery()
        query = (query.join(RegistrationJob, RegistrationJob.task_id == Task.id)
                 .join(latest, RegistrationJob.id == latest.c.id)
                 .filter(Task.requester_id == user.id, Task.workflow_version.in_((2, 3)), Task.status == "approved",
                         RegistrationJob.status.in_(STALL_STATUSES)))
    if assignee_id is not None:
        query = query.filter(Task.assignee_id == assignee_id)
    if q.strip():
        query = query.filter(or_(Task.sku.contains(q.strip(), autoescape=True), Task.product_name.contains(q.strip(), autoescape=True)))
    counts = {s: 0 for s in svc.STATES}
    counts.update(dict(query.with_entities(Task.status, func.count(Task.id)).group_by(Task.status).all()))
    if status:
        if status not in svc.STATES:
            raise HTTPException(422, "任务状态无效")
        query = query.filter(Task.status == status)
    total = query.count()
    rows = query.order_by(Task.created_at.desc(), Task.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    names = dict(db.query(User.id, User.full_name).all())
    cancellation_by_task = svc.cancellations(db, [t.id for t in rows if t.status == "cancelled"])
    upload_times = dict(db.query(ImportBatch.id, ImportBatch.created_at).filter(ImportBatch.id.in_({t.batch_id for t in rows})).all())
    items = [svc.task_data(t, user, db, names=names, read_only=preview_user_id is not None or scope == "references",
                           cancellation_by_task=cancellation_by_task, upload_times=upload_times) for t in rows]
    return {"items": _current_lingxing(items, db), "total": total, "counts": counts}


@router.get("/template")
def template(user=Depends(acl.access), db: Session = Depends(get_db), mode: str = Query("sourcing", pattern="^(sourcing|direct)$"),
             business_line: str | None = Query(None, pattern="^(jingpu|puhuo)$")):
    acl.require_importer(user, db)
    path = DIRECT_TEMPLATE if mode == "direct" else TEMPLATE
    if mode == "direct":
        filename = f"{'精铺' if business_line == 'jingpu' else '铺货'}产品表-原模板.xlsx"
    else:
        filename = "铺货产品表-ERP模板-v2.xlsx"
    if not path.is_file():
        raise HTTPException(503, "铺货产品模板未部署，请联系管理员")
    return Response(path.read_bytes(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/tasks/{tid}")
def detail(tid: int, user=Depends(acl.access), db: Session = Depends(get_db), preview_user_id: int | None = None):
    if preview_user_id is not None:
        acl.preview_user(preview_user_id, user, db)
    task, reference_only = references.readable_task(tid, user, db)
    if preview_user_id is not None and task.assignee_id != preview_user_id:
        raise HTTPException(404, "任务不属于当前查看的员工")
    item = (references.reference_data(task, user, db, detail=True) if reference_only else
            svc.task_data(task, user, db, detail=True, read_only=preview_user_id is not None))
    _current_lingxing([item], db)
    
    try:
        current = source.fetch_products([item["sku"]]).get(item["sku"], {"match_state": "unmatched"})
    except source.SourceUnavailable:
        current = {"match_state": "unavailable"}
    item["current_source_data"] = svc.public_source(current)
    return item


@router.post("/tasks/{tid}/forward-reference")
def forward_reference(tid: int, body: ForwardReference, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        task = locked(tid, user, db, body.version)
        return references.forward(db, task, user, body)


def _preview(data, filename, defaults, user, db):
    acl.require_importer(user, db)
    direct = defaults.entry_mode == "direct"
    flexible = direct and defaults.direct_mode == 'jingpu'
    if direct and not flexible and not defaults.product_measurements_confirmed:
        raise HTTPException(422, "请确认原表长宽高为产品尺寸(cm)，实重为产品净重(kg)，不能使用包装尺寸或毛重")
    
    db.rollback()
    try:
        rows = importer.parse_workbook(data, entry_mode=defaults.entry_mode, sheet_index=defaults.sheet_index,
                                      **({'direct_mode':'jingpu'} if flexible else {}))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    direct_contexts = direct_import.contexts(rows) if direct else {}
    skus = [r["sku"] for r in rows if r.get("sku")]
    try:
        sources = source.fetch_products(skus)
        missing_state = "unmatched"
    except source.SourceUnavailable:
        sources, missing_state = {}, "unavailable"
    lingxing = jingpu_import.statuses(skus) if flexible else source.fetch_lingxing_status(skus)
    if direct:
        rows = import_components.resolve(rows, lingxing)
        direct_contexts = direct_import.contexts(rows)
    acl.require_importer(user, db)
    existing, reusable = import_recovery.duplicates(db, skus, user, direct=direct)
    with atomic(db):
        batch = ImportBatch(requester_id=user.id, filename=filename, digest=hashlib.sha256(data).hexdigest(), content=data, rows=[])
        db.add(batch)
        db.flush()
        saved = []
        for raw in rows:
            r = {k: v for k, v in raw.items() if k not in {"image", "image_mime", "images"}}
            r["requirements"] = dict(r.get("requirements", {}))
            for key, value in defaults.model_dump(include={"country", "sale_price", "shipping_mode"}).items():
                if r["requirements"].get(key) in (None, ""):
                    r["requirements"][key] = value
            try:
                r["requirements"] = validate_requirements(
                    r["product_name"], r["requirements"], entry_mode=defaults.entry_mode)
            except ValueError as exc:
                if str(exc) not in r["errors"]:
                    r["errors"].append(str(exc))
            r["source_data"] = dict(sources.get(r["sku"], {"match_state": missing_state}))
            if direct:
                r["source_data"]["_direct_import"] = direct_contexts[r["row_number"]]
            r["duplicate"] = r["sku"] in existing
            import_recovery.annotate(r, reusable)
            r["image_asset_id"] = None
            r["image_asset_ids"] = []
            images = raw.get("images", [])
            if not images and raw.get("image"):
                images = [{"content": raw["image"], "mime": raw.get("image_mime") or "image/png"}]
            for number, picture in enumerate(images, 1):
                extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}[picture["mime"]]
                asset = Asset(batch_id=batch.id, uploaded_by=user.id, kind="product", filename=f"product-{r['row_number']}-{number}.{extension}", mime=picture["mime"], size=len(picture["content"]), content=picture["content"])
                db.add(asset)
                db.flush()
                r["image_asset_ids"].append(asset.id)
            if r["image_asset_ids"]:
                r["image_asset_id"] = r["image_asset_ids"][0]
            if direct:
                r["workflow_version"] = direct_import.WORKFLOW
                if r["direct_role"] != "combo" and r["requirements"].get("供应商起订量") in (None, ""):
                    r["requirements"]["供应商起订量"] = defaults.supplier_moq
                if import_components.reference(r):
                    r["_reference_original_errors"] = list(r["errors"])
                    r["errors"] = import_components.identity_errors(r)
                    r["duplicate"] = False
                elif not r.get('_result'):
                    try:
                        direct_import.snapshot(r["sku"], r["product_name"], r["requirements"], r["image_asset_ids"], user,
                                               context=direct_contexts[r["row_number"]])
                    except ValueError as exc:
                        r["errors"].append(str(exc))
                if not r.get('_result') and lingxing.get(r["sku"]) == "uploaded" and not import_components.reference(r):
                    r["errors"].append("SKU已录入领星，直接录入不覆盖已有商品")
            saved.append(r)
        batch.rows = saved
    result = import_batches.public_batch(batch, batch.rows, db)
    for row in result["rows"]:
        row["source_data"]["lingxing_status"] = lingxing.get(row["sku"], "unknown")
    return result


@router.post("/imports/worksheets")
async def worksheets(file: UploadFile = File(...), user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    if not filename.lower().endswith(".xlsx") or len(filename) > 200:
        raise HTTPException(422, "请上传 .xlsx 开发需求表")
    data = await file.read(MAX_UPLOAD + 1)
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(422, "文件不能为空，且不能超过 20MB")
    db.rollback()
    try:
        return {"worksheets": await run_in_threadpool(importer.workbook_sheets, data)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/imports/preview")
async def preview(file: UploadFile = File(...), defaults: str = Form("{}"), user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    if not filename.lower().endswith(".xlsx") or len(filename) > 200:
        raise HTTPException(422, "请上传 .xlsx 开发需求表")
    try:
        parsed_defaults = Defaults.model_validate_json(defaults)
    except ValidationError:
        raise HTTPException(422, "批次国家、售价、运输方式或工作表选择格式不正确") from None
    data = await file.read(MAX_UPLOAD + 1)
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(422, "文件不能为空，且不能超过 20MB")
    return await run_in_threadpool(_preview, data, filename, parsed_defaults, user, db)


@router.get("/imports")
def imports(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=Depends(acl.access), db: Session = Depends(get_db),
            entry_mode: str | None = Query(None, pattern="^(sourcing|direct)$"),
            direct_mode: str | None = Query(None, pattern='^(standard|jingpu)$')):
    acl.require_importer(user, db)
    q = db.query(ImportBatch).options(defer(ImportBatch.content)).filter_by(requester_id=user.id)
    if entry_mode is not None:
        
        version = ImportBatch.rows[0]["workflow_version"].as_integer()
        q = q.filter(version == direct_import.WORKFLOW if entry_mode == "direct" else
                     or_(version.is_(None), version != direct_import.WORKFLOW))
    if direct_mode is not None:
        flag = ImportBatch.rows[0][jingpu_import.KEY].as_integer()
        q = q.filter(flag == 1 if direct_mode == 'jingpu' else or_(flag.is_(None), flag != 1))
    total = q.count()
    return {"total": total, "items": [{"id": b.id, "filename": b.filename, "status": b.status, "created_at": b.created_at, "confirmed_at": b.confirmed_at, "row_count": len(b.rows),
            "receipt": import_batches.receipt(b, import_batches.stored_rows(b, db), db)}
            for b in q.order_by(ImportBatch.id.desc()).offset((page - 1) * page_size).limit(page_size)]}


def owned_batch(bid, user, db, lock=False):
    query = db.query(ImportBatch).options(defer(ImportBatch.content)).filter_by(id=bid, requester_id=user.id)
    batch = (query.populate_existing().with_for_update() if lock else query).first()
    if not batch:
        raise HTTPException(404, "导入批次不存在或无权访问")
    return batch


@router.get("/imports/{bid}")
def import_detail(bid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    batch = owned_batch(bid, user, db)
    rows = import_batches.stored_rows(batch, db)
    direct = bool(rows) and all(r.get("workflow_version") == direct_import.WORKFLOW for r in rows)
    existing, reusable = import_recovery.duplicates(db, [r["sku"] for r in rows], user, direct=direct)
    for row in rows:
        if not row.get("_result"):
            row["duplicate"] = row["sku"] in existing and not import_components.reference(row)
            import_recovery.annotate(row, reusable)
    result = import_batches.public_batch(batch, rows, db)
    db.rollback()
    statuses = jingpu_import.statuses([r['sku'] for r in rows]) if jingpu_import.batch_enabled(rows) else source.fetch_lingxing_status([r["sku"] for r in rows])
    for row in result["rows"]:
        if row["source_data"].get("lingxing_status_source") != "registration_readback":
            row["source_data"]["lingxing_status"] = statuses.get(row["sku"], "unknown")
    return result


@router.post("/imports/{bid}/precheck")
def precheck_import(bid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import import_precheck
    acl.require_importer(user, db)
    batch = owned_batch(bid, user, db)
    rows = import_batches.stored_rows(batch, db)
    if not rows or any(r.get("workflow_version") != 3 for r in rows):
        raise HTTPException(422, "预检仅适用于运营直接录入批次")
    existing, reusable = import_recovery.duplicates(db, [r["sku"] for r in rows], user, direct=True)
    for row in rows:
        if not row.get("_result"):
            row["duplicate"] = row["sku"] in existing and not import_components.reference(row)
            import_recovery.annotate(row, reusable)
    
    valid_assets = {aid for aid, in db.query(Asset.id).filter(
        Asset.batch_id == batch.id, Asset.uploaded_by == user.id, Asset.kind == "product")}
    checked_fingerprint = import_precheck.fingerprint(batch)
    db.rollback()
    statuses = jingpu_import.statuses([r['sku'] for r in rows]) if jingpu_import.batch_enabled(rows) else source.fetch_lingxing_status([r["sku"] for r in rows])
    return import_precheck.report(batch, rows, user, statuses, valid_assets, checked_fingerprint,
                                 reference_errors=import_components.reference_issues(rows, statuses))


@router.get("/imports/{bid}/components/lookup")
def lookup_import_component(bid: int, sku: str = Query(min_length=1, max_length=100),
                            user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    batch = owned_batch(bid, user, db)
    if batch.status not in {"preview", "partial"} or any(r.get("workflow_version") != 3 for r in batch.rows):
        raise HTTPException(409, "仅未完成的直接录入批次可选择已有子品")
    db.rollback()
    try:
        return import_components.lookup(sku.strip())
    except (ValueError, import_components.RegistrationError) as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/imports/{bid}/refresh-components")
def refresh_import_components(bid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import import_edit, import_precheck
    acl.require_importer(user, db)
    batch = owned_batch(bid, user, db)
    if batch.status not in {"preview", "partial"} or not batch.rows or any(r.get("workflow_version") != 3 for r in batch.rows):
        raise HTTPException(409, "仅未完成的直接录入批次可核对子品关系")
    rows, checked = deepcopy(batch.rows), import_precheck.fingerprint(batch)
    db.rollback()
    statuses = jingpu_import.statuses([r['sku'] for r in rows]) if jingpu_import.batch_enabled(rows) else source.fetch_lingxing_status([r["sku"] for r in rows])
    resolved = import_components.resolve(rows, statuses)
    with atomic(db):
        batch = owned_batch(bid, user, db, lock=True)
        if checked != import_precheck.fingerprint(batch):
            raise HTTPException(409, "核验期间资料已变化，请刷新后重新核对子品关系")
        import_edit.clear_validation_errors(rows, user)
        import_edit.apply_references(rows, resolved)
        import_edit.revalidate(rows, user)
        for row in rows:
            if not row.get("_result"):
                row.setdefault("_edits", []).append({"actor_id": user.id, "at": datetime.now().isoformat(),
                    "action": "refresh_component_references", "references": deepcopy(row.get("_component_references", {}))})
        batch.rows = rows
        return import_batches.public_batch(batch, rows, db)


@router.post("/imports/{bid}/rows/{row_number}/merge-identical")
def merge_import_duplicates(bid: int, row_number: int, body: Version,
                            user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import import_precheck
    acl.require_importer(user, db)
    with atomic(db):
        batch = owned_batch(bid, user, db, lock=True)
        rows = import_precheck.merge_identical(batch, row_number, body.version, user, db)
        return import_batches.public_batch(batch, rows, db)


@router.put("/imports/{bid}/rows/{row_number}")
def edit_import_row(bid: int, row_number: int, body: ImportRowEdit,
                    user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import import_edit
    acl.require_importer(user, db)
    sku_source = None
    component_rows = None
    checked = None
    if body.composition is not None:
        from supply_chain.import_precheck import fingerprint
        batch = owned_batch(bid, user, db)
        checked = fingerprint(batch)
        pending = deepcopy(batch.rows)
        target = next((r for r in pending if r["row_number"] == row_number), None)
        if not target or target.get("_result") or target.get("_edit_version", 1) != body.version:
            raise HTTPException(409, "资料已变化，请刷新后重新修改组合")
        target["requirements"].update({"产品类型": "组合" if body.composition.product_type == "combo" else "普通",
            "组合明细": ";".join(f"{c.sku}*{c.quantity}" for c in body.composition.components)})
        db.rollback()
        component_rows = import_components.resolve(pending, source.fetch_lingxing_status([r["sku"] for r in pending]),
            declared={row_number: {c.sku.strip() for c in body.composition.components if c.existing}})
    if body.sku is not None:
        owned_batch(bid, user, db)
        db.rollback()
        sku_source = import_edit.lookup_sku(body.sku)
    with atomic(db):
        batch = owned_batch(bid, user, db, lock=True)
        if checked is not None and checked != fingerprint(batch):
            raise HTTPException(409, "核验期间资料已变化，请刷新后重新修改组合")
        try:
            rows = import_edit.update(batch, row_number, body, user, db, sku_source=sku_source, component_rows=component_rows)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        result = import_batches.public_batch(batch, rows, db)
    return result


@router.post('/imports/{bid}/rows/{row_number}/keep-duplicate')
def keep_duplicate(bid: int, row_number: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    with atomic(db):
        batch = owned_batch(bid,user,db,lock=True)
        try:
            rows = jingpu_import.choose_duplicate(batch,row_number,body.version,user)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
        result = import_batches.public_batch(batch,rows,db)
    return result


@router.post("/imports/{bid}/cancel")
def cancel_import(bid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    with atomic(db):
        batch = owned_batch(bid, user, db, lock=True)
        rows = import_batches.stored_rows(batch, db)
        if batch.status not in {"confirmed", "cancelled"}:
            for row in rows:
                if not row.get("_result"):
                    row["_result"] = {"status": "skipped", "reason": "已取消未导入行"}
            batch.rows, batch.status = rows, "cancelled"
        result = import_batches.receipt(batch, rows, db)
    return result


@router.post("/imports/{bid}/confirm")
def confirm(bid: int, body: Confirm, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import archive
    from supply_chain.registration_gateway import RegistrationError
    acl.require_importer(user, db)
    from supply_chain.import_precheck import fingerprint
    initial = owned_batch(bid, user, db)
    if initial.status in {"confirmed", "cancelled"}:
        return import_batches.receipt(initial, import_batches.stored_rows(initial, db), db)
    checked, initial_rows = fingerprint(initial), deepcopy(initial.rows)
    db.rollback()
    flexible = jingpu_import.batch_enabled(initial_rows)
    modern_direct = (body.precheck_fingerprint is not None or flexible) and all(r.get("workflow_version") == 3 for r in initial_rows)
    if modern_direct or any(r.get("_component_references") for r in initial_rows):
        statuses = jingpu_import.statuses([r['sku'] for r in initial_rows]) if flexible else source.fetch_lingxing_status([r["sku"] for r in initial_rows])
        for row in initial_rows if modern_direct else []:
            if row.get("_result") or import_components.reference(row) or body.row_numbers and row["row_number"] not in body.row_numbers:
                continue
            if statuses.get(row["sku"], "unknown") == "uploaded":
                raise HTTPException(409, f"{row['sku']} 已在领星存在，不能作为新商品录入；组合子品请先核验引用")
            if statuses.get(row["sku"], "unknown") == "unknown":
                raise HTTPException(503, "领星镜像暂不可核验，请稍后重新预检；本次未创建任务")
        try:
            import_components.assert_current(initial_rows, statuses, set(body.row_numbers))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
    with atomic(db):
        b = owned_batch(bid, user, db, lock=True)
        rows = import_batches.stored_rows(b, db)
        if b.status in {"confirmed", "cancelled"}:
            return import_batches.receipt(b, rows, db)
        if checked != fingerprint(b):
            raise HTTPException(409, "核验期间资料已变化，请刷新后重新预检")
        selected = set(body.row_numbers)
        if selected - {r["row_number"] for r in rows}:
            raise HTTPException(422, "所选行不属于本批次")
        if selected and all(r.get("_result") for r in rows if r["row_number"] in selected):
            return import_batches.receipt(b, rows, db)
        if body.precheck_fingerprint is not None:
            from supply_chain.import_precheck import fingerprint
            if body.precheck_fingerprint != fingerprint(b):
                raise HTTPException(409, "批次资料已变化，请重新预检后再确认录入")
        if body.precheck_fingerprint is not None or flexible:
            if selected:
                selected_skus = {r["sku"] for r in rows if r["row_number"] in selected or r.get("_result", {}).get("status") == "created"}
                for row in rows:
                    if row["row_number"] in selected and not row.get("_result"):
                        context = row["source_data"].get("_direct_import", {})
                        missing = [c["sku"] for c in context.get("group_list", [])
                                   if c["sku"] not in selected_skus and c["sku"] not in context.get("references", {})]
                        if missing:
                            raise HTTPException(422, "请同时勾选尚未确认的采购子SKU：" + "、".join(missing))
        if selected and any(r.get("errors") and r["row_number"] in selected and not r.get("_result") for r in rows):
            raise HTTPException(422, "所选行存在校验错误，请修正后重新上传")
        direct = bool(rows) and all(r.get("workflow_version") == direct_import.WORKFLOW for r in rows)
        coordinator = user if direct else acl.valid_coordinator(db)
        needs_archive = False
        created_tasks = []
        existing, reusable = import_recovery.duplicates(db, [r["sku"] for r in rows], user,
                                                     direct=direct, lock=True)
        for r in rows:
            if r.get("_result"):
                continue
            if selected and r["row_number"] not in selected:
                continue
            if import_components.reference(r):
                r["_result"] = {"status": "referenced", "reason": "引用领星已有子品，未创建商品或改写资料",
                                "product_id": import_components.reference(r)["product_id"]}
                continue
            if r.get("errors") or r["sku"] in existing:
                r["_result"] = {"status": "skipped", "reason": "；".join(r.get("errors") or ["SKU 已存在，不覆盖原任务"])}
                continue
            try:
                requirements = validate_requirements(r["product_name"], r["requirements"],
                    entry_mode="direct" if r.get("workflow_version") == direct_import.WORKFLOW else "sourcing")
            except ValueError as exc:
                raise HTTPException(422, f"第{r['row_number']}行：{exc}，请修正后重新上传") from None
            if r["sku"] in reusable:
                t = import_recovery.reuse(db, reusable[r["sku"]], {**r, "requirements": requirements}, b, user)
            else:
                t = Task(sku=r["sku"], product_name=r["product_name"], requester_id=user.id, coordinator_id=coordinator.id,
                         batch_id=b.id, row_number=r["row_number"], requirements=requirements, source_data=r["source_data"], image_asset_id=r["image_asset_id"],
                         workflow_version=r.get("workflow_version", 1))
            db.add(t)
            db.flush()
            aids = r.get("image_asset_ids", [t.image_asset_id] if t.image_asset_id else [])
            if t.workflow_version in {2, 3}:
                try:
                    names = archive.image_names(t.sku, len(aids))
                except RegistrationError:
                    raise HTTPException(422, "SKU不能作为共享盘文件名") from None
                needs_archive = True
            for index, aid in enumerate(aids):
                asset = db.get(Asset, aid)
                asset.task_id = t.id
                if t.workflow_version in {2, 3}:
                    asset.filename = names[index][:-4] + "." + {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp"}[asset.mime]
            svc.audit(db, t, user, "import", "运营提交开发需求", batch_id=b.id, row_number=t.row_number,
                      sheet_name=r.get("sheet_name"), excel_row_number=r.get("excel_row_number"), workflow_version=t.workflow_version,
                      uploaded_at=b.created_at.isoformat(), imported_at=t.created_at.isoformat())
            if direct:
                try:
                    direct_import.enqueue(db, t, user)
                except ValueError as exc:
                    raise HTTPException(422, f"第{r['row_number']}行：{exc}") from None
            r["_result"] = {"status": "created", "task_id": t.id}
            created_tasks.append(t)
            existing.add(t.sku)
        
        used_references = {sku for t in created_tasks for sku in (t.source_data or {}).get("_direct_import", {}).get("references", {})}
        for row in rows:
            if not row.get("_result") and import_components.reference(row) and sku_key(row["sku"]) in {sku_key(s) for s in used_references}:
                row["_result"] = {"status": "referenced", "reason": "引用领星已有子品，未创建商品或改写资料",
                                  "product_id": import_components.reference(row)["product_id"]}
        b.status = "partial" if any(not r.get("_result") for r in rows) else "confirmed"
        b.confirmed_at = datetime.now()
        notice_id = import_notifications.prepare(db, b, created_tasks, user, coordinator)
        if notice_id:
            created_ids = {task.id for task in created_tasks}
            for row in rows:
                if row.get("_result", {}).get("task_id") in created_ids:
                    row["_result"]["notification_event_id"] = notice_id
        b.rows = rows
        if needs_archive:
            archive.enqueue(b, svc.name(user))
        result = import_batches.receipt(b, rows, db)
    if notice_id:
        delivered = import_notifications.deliver(db, notice_id)
        result["notifications"] = [delivered if n["id"] == notice_id else n for n in result["notifications"]]
    return result


@router.post("/imports/{bid}/notifications/{event_id}/retry")
def retry_import_notification(bid: int, event_id: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_importer(user, db)
    batch = owned_batch(bid, user, db)
    rows = import_batches.stored_rows(batch, db)
    notice_ids = {r.get("_result", {}).get("notification_event_id") for r in rows}
    event = db.query(Event).filter_by(id=event_id, action=import_notifications.ACTION).first()
    if event_id not in notice_ids or event is None or event.snapshot.get("batch_id") != bid:
        raise HTTPException(404, "该批次没有此分配提醒")
    
    db.rollback()
    import_notifications.deliver(db, event_id)
    batch = owned_batch(bid, user, db)
    return import_batches.receipt(batch, import_batches.stored_rows(batch, db), db)


@router.post("/imports/{bid}/archive/retry")
def retry_archive(bid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import archive
    acl.require_importer(user, db)
    with atomic(db):
        batch = owned_batch(bid, user, db, lock=True)
        if batch.archive_status in archive.RETRYABLE:
            archive.enqueue(batch, svc.name(user))
            batch.archive = {**batch.archive, "retry_requests": [*batch.archive.get("retry_requests", []),
                {"actor_id": user.id, "actor_name": svc.name(user), "at": datetime.now().isoformat()}]}
        elif batch.archive_status not in {"queued", "running", "completed"}:
            raise HTTPException(409, "该批次没有已确认的归档任务")
        result = import_batches.receipt(batch, import_batches.stored_rows(batch, db), db)
    return result


@router.post("/tasks/assign-batch")
def assign_batch(body: BatchAssign, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    acl.valid_assignee(body.assignee_id, db)
    if len({x.id for x in body.items}) != len(body.items):
        raise HTTPException(422, "任务不能重复选择")
    with atomic(db):
        rows = []
        assignment = body.model_dump(exclude={"items"}, exclude_unset=True)
        for item in sorted(body.items, key=lambda x: x.id):
            t = locked(item.id, user, db, item.version)
            payload = Assign(version=item.version, **assignment)
            svc.check_assign(t, payload)
            rows.append((t, payload))
        for t, payload in rows:
            svc.assign(db, t, user, payload)
        notice_ids = notifications.prepare_assignment(db, [t for t, _ in rows], user)
    
    notifications.deliver_assignment(db, notice_ids)
    return {"assigned": len(rows)}


@router.post("/tasks/{tid}/assign")
def assign(tid: int, body: Assign, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    acl.valid_assignee(body.assignee_id, db)
    with atomic(db):
        t = locked(tid, user, db, body.version)
        svc.check_assign(t, body)
        svc.assign(db, t, user, body)
        notice_ids = notifications.prepare_assignment(db, [t], user)
    
    notifications.deliver_assignment(db, notice_ids)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/start")
def start(tid: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        acl.require_source(t, user, db)
        t.status = "sourcing"
        svc.touch(t)
        svc.audit(db, t, user, "start")
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/cancelled-product/preview")
def preview_cancelled_product(tid: int, body: CancelledProductEdit, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import cancelled_product
    t = locked(tid, user, db, body.version)
    return cancelled_product.preview(db, t, user, body)


@router.put("/tasks/{tid}/cancelled-product")
def save_cancelled_product(tid: int, body: CancelledProductEdit, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import cancelled_product
    with atomic(db):
        t = locked(tid, user, db, body.version)
        cancelled_product.save(db, t, user, body)
    return svc.task_data(t, user, db, True)


@router.put("/tasks/{tid}/requirements")
def requirements(tid: int, body: Requirements, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if not acl.requirements_owner(t, user, db):
            raise HTTPException(403, "仅原需求运营可修改需求资料")
        job = (db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc())
               .with_for_update().first()) if t.status == "approved" else None
        reason = acl.requirements_edit_block_reason(t, user, db, job)
        if reason:
            raise HTTPException(409, reason)
        if t.status == "approved":
            from supply_chain.registration_correction import correct
            correct(db, t, job, user, body, requirements_only=True)
            return svc.task_data(t, user, db, True)
        before = {"product_name": t.product_name, "requirements": t.requirements}
        try:
            normalized = validate_requirements(body.product_name, body.requirements,
                entry_mode="direct" if t.workflow_version == direct_import.WORKFLOW else "sourcing")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        t.product_name, t.requirements = body.product_name, normalized
        svc.touch(t)
        svc.audit(db, t, user, "requirements", before=before,
                  after={"product_name": t.product_name, "requirements": t.requirements})
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/resubmit")
def resubmit(tid: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if t.status != "needs_info" or not acl.can_edit_requirements(t, user, db):
            raise HTTPException(403, "仅需求运营可重新提交待补充任务")
        if t.workflow_version == direct_import.WORKFLOW:
            try:
                direct_import.enqueue(db, t, user)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            return svc.task_data(t, user, db, True)
        previous_assignee_id = t.assignee_id
        assignee = db.get(User, t.assignee_id) if t.workflow_version == 2 and t.assignee_id else None
        if assignee and assignee.id != t.requester_id and acl.sourcing(assignee, db):
            t.status = "returned"
        else:
            acl.valid_coordinator(db)
            t.status, t.assignee_id = "pending_assignment", None
        svc.touch(t)
        svc.audit(db, t, user, "resubmit", previous_assignee_id=previous_assignee_id)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/withdraw")
def withdraw(tid: int, body: Reason, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        previous_status = t.status
        if acl.can_withdraw_requirements(t, user, db):
            t.status, action = "needs_info", "withdraw_requirements"
        elif acl.can_withdraw_submission(t, user, db):
            t.status, action = "returned", "withdraw_submission"
        else:
            raise HTTPException(403, "仅原需求提交人可撤回处理中需求，或当前采购可撤回待审方案；已结束任务不能撤回")
        svc.touch(t)
        svc.audit(db, t, user, action, body.reason, previous_status=previous_status)
    return svc.task_data(t, user, db, True)


@router.put("/tasks/{tid}/candidate")
def save_candidate(tid: int, body: SaveCandidate, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        acl.require_source(t, user, db)
        svc.check_evidence(db, t, body.candidate.evidence_asset_ids)
        svc.check_photos(db, t, body.candidate.photo_asset_ids)
        if body.candidate.id:
            c = svc.candidate_for(db, t, body.candidate.id)
        else:
            if db.query(Candidate.id).filter_by(task_id=t.id).count() >= 20:
                raise HTTPException(422, "每个任务最多记录 20 个供应商方案")
            c = Candidate(task_id=t.id, author_id=user.id)
            db.add(c)
        c.data = body.candidate.model_dump(exclude={"id"})
        from supply_chain.bundle import normalize as normalize_bundle
        c.data = normalize_bundle(t, c.data)
        if t.workflow_version == 2:
            product_price, freight = c.data.get("product_price"), c.data.get("purchase_freight")
            total = None if product_price is None or freight is None else Decimal(str(product_price)) + Decimal(str(freight))
            if total is not None and total > 10000000:
                raise HTTPException(422, "含物流成本不能超过10000000")
            total = total.quantize(Decimal("0.0001")) if total is not None else None
            if total is not None and total <= 0:
                raise HTTPException(422, "含物流成本按四位小数计价后必须大于0")
            c.data = {**c.data, "price": float(total) if total is not None else None}
        c.updated_at = datetime.now()
        svc.touch(t)
        db.flush()
        svc.audit(db, t, user, "candidate", candidate_id=c.id, candidate=c.data)
    return svc.task_data(t, user, db, True)


def _save_assets(files, tid, user, db, version):
    with atomic(db):
        t = locked(tid, user, db, version)
        if not acl.can_source(t, user, db) and not acl.can_edit_assets(t, user, db):
            raise HTTPException(403, "当前任务不可补充附件")
        historical = svc.submitted_evidence(db, t.id)
        count, size = db.query(func.count(Asset.id), func.coalesce(func.sum(Asset.size), 0)).filter_by(task_id=t.id, kind="evidence").filter(Asset.id.notin_(historical)).one()
        if count + len(files) > 10 or size + sum(len(data) for _, data, _ in files) > 30 * 1024 * 1024:
            raise HTTPException(422, "当前轮次最多 10 个新增证据附件，合计不超过 30MB")
        saved = []
        for filename, data, mime in files:
            a = Asset(task_id=t.id, uploaded_by=user.id, filename=filename, content=data, size=len(data), kind="evidence", mime=mime)
            db.add(a)
            db.flush()
            saved.append(svc.asset_data(a))
        svc.touch(t)
        svc.audit(db, t, user, "attachments", files=[x["filename"] for x in saved])
    return {"assets": saved, "version": t.version}


async def _read_asset_files(files, *, images_only=False):
    content = []
    for file in files:
        filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
        if not filename or len(filename) > 200 or any(ord(c) < 32 for c in filename):
            raise HTTPException(422, "附件文件名无效")
        data = await file.read(5 * 1024 * 1024 + 1)
        if not data or len(data) > 5 * 1024 * 1024:
            raise HTTPException(422, "单个证据附件需为 5MB 以内的图片或 PDF")
        if not images_only and data.startswith(b"%PDF-") and filename.lower().endswith(".pdf"):
            mime = "application/pdf"
        else:
            try:
                with Image.open(io.BytesIO(data)) as img:
                    if img.width * img.height > 20000000 or img.format not in {"PNG", "JPEG", "WEBP"}:
                        raise ValueError()
                    mime = Image.MIME[img.format]
                    img.verify()
            except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
                message = "仅支持有效 PNG/JPEG/WebP 图片" + ("" if images_only else "或 PDF")
                raise HTTPException(422, message) from None
        content.append((filename, data, mime))
    return content


@router.post("/tasks/{tid}/assets")
async def upload_assets(tid: int, version: int = Form(..., ge=1), files: list[UploadFile] = File(...), user=Depends(acl.access), db: Session = Depends(get_db)):
    if not 1 <= len(files) <= 10:
        raise HTTPException(422, "请选择 1 至 10 个图片或 PDF 附件")
    content = await _read_asset_files(files)
    return await run_in_threadpool(_save_assets, content, tid, user, db, version)


@router.delete("/tasks/{tid}/assets/{aid}")
def delete_asset(tid: int, aid: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if not acl.can_source(t, user, db) and not acl.can_edit_assets(t, user, db):
            raise HTTPException(403, "当前任务不可修改附件")
        a = db.query(Asset).options(defer(Asset.content)).filter_by(id=aid, task_id=tid, kind="evidence").first()
        if not a:
            raise HTTPException(404, "草稿附件不存在")
        if aid in svc.protected_evidence(db, tid):
            raise HTTPException(422, "供应商方案引用或已提交审核的证据不能删除")
        filename = a.filename
        db.delete(a)
        svc.touch(t)
        svc.audit(db, t, user, "delete_draft_attachment", filename, asset_id=aid)
    return svc.task_data(t, user, db, True)


@router.get("/assets/{aid}")
def asset(aid: int, user=Depends(acl.access), db: Session = Depends(get_db)):
    a = db.query(Asset).options(defer(Asset.content)).filter_by(id=aid).first()
    if not a:
        raise HTTPException(404, "附件不存在或无权访问")
    if a.task_id:
        task, reference_only = references.readable_task(a.task_id, user, db)
        if reference_only and a.id not in references.asset_ids(task, db):
            raise HTTPException(404, "附件不存在或无权访问")
    elif a.uploaded_by != user.id or not acl.importer(user, db):
        raise HTTPException(404, "附件不存在或无权访问")
    disposition = "inline" if a.mime.startswith("image/") else "attachment"
    return Response(a.content, media_type=a.mime, headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(a.filename)}", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/tasks/{tid}/submit")
def submit(tid: int, body: Submit, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        svc.submit(db, t, user, body)
        notice = notifications.prepare(db, t, user)
        notice_id = notice.id if notice else None
    if notice_id:
        try:
            notifications.deliver(db, notice_id)
        except Exception as exc:
            db.rollback()
            notifications.logger.error("supply_chain.review_notice_delivery_interrupted event_id=%s error_type=%s", notice_id, type(exc).__name__)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/review")
def review(tid: int, body: Review, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        svc.review(db, t, user, body)
    if body.decision == "approve" and t.workflow_version == 1:
        t = run_writeback(tid, t.version, user, db)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/review/transfer")
def transfer_review(tid: int, body: TransferReview, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    with atomic(db):
        t = locked(tid, user, db, body.version)
        svc.transfer_review(db, t, user, body)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/writeback")
def writeback(tid: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    t = run_writeback(tid, body.version, user, db)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/registration/correction")
def correct_registration(tid: int, body: RegistrationCorrection, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain import registration_correction
    with atomic(db):
        t = locked(tid, user, db, body.version)
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        registration_correction.correct(db, t, job, user, body)
    return svc.task_data(t, user, db, True)


@router.get("/tasks/{tid}/registration/export.xlsx")
def export_registration(tid: int, user=Depends(acl.access), db: Session = Depends(get_db), preview_user_id: int | None = None):
    from supply_chain.registration_export import workbook
    if preview_user_id is not None:
        acl.preview_user(preview_user_id, user, db)
    task = acl.task_or_404(tid, user, db)
    if preview_user_id is not None and task.assignee_id != preview_user_id:
        raise HTTPException(404, "任务不属于当前查看的员工")
    content, filename = workbook(db, task)
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/tasks/{tid}/registration/retry")
def retry_registration(tid: int, body: Version, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain.registration import RETRYABLE
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if not direct_import.can_recover(t, user, db) and not (
                acl.requirements_owner(t, user, db) and t.assignee_id != user.id):
            raise HTTPException(403, "仅原需求运营可继续领星录入")
        if t.workflow_version not in {2, 3} or t.status != "approved":
            raise HTTPException(422, "仅原运营已审核通过的新流程可以重试录入")
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        if not job or job.status not in RETRYABLE:
            raise HTTPException(409, "录入状态已改变，请刷新后核对")
        from supply_chain.reference_reviews import public as reference_review_state
        if reference_review_state(db, t, job, user)["status"] == "pending":
            raise HTTPException(409, "正在等待组长复核，批准后自动继续，无需重复提交录入")
        previous_status = job.status
        job.progress = {k: v for k, v in (job.progress or {}).items() if k != "stall_notified"}
        job.status, job.next_attempt_at, job.attempts = "queued", None, 0
        job.message, job.updated_at = "已排队核验并继续录入，保留外部请求记录，不重复计绩效", datetime.now()
        svc.ensure_archive(db, t, user)
        svc.touch(t)
        svc.audit(db, t, user, "registration_retry", "原运营确认继续领星录入", job_id=job.id, previous_status=previous_status)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/registration/direct")
def direct_registration(tid: int, body: DirectRegistration, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain.registration_direct import authorize
    with atomic(db):
        t = locked(tid, user, db, body.version)
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        authorize(db, t, job, user, body)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/registration/skip-risk")
def skip_registration_risk(tid: int, body: RiskWaiver, user=Depends(acl.access), db: Session = Depends(get_db)):
    from supply_chain.registration_waiver import waive
    with atomic(db):
        task = locked(tid, user, db, body.version)
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        waive(db, task, job, user, body)
    return svc.task_data(task, user, db, True)


@router.post("/tasks/{tid}/registration/confirm-absent")
def confirm_registration_absent(tid: int, body: Reason, user=Depends(acl.access), db: Session = Depends(get_db)):
    """主管人工去领星核对过「确实没有这条记录」，解除已发送标记后重新录入。

    ★★ 这是 `verification_required` / `conflict` 唯一的出口。系统自己永远不解：
    写请求发出去之后响应丢了，它分不清「对方没收到」和「对方收到了但我们没读回」，
    自动放行就等于可能建出第二份商品。所以必须有人真去领星查过，并且留下原因。

    解除之后并不是盲目重发：execute() 在每个写接口之前仍然会再查一次 SKU / 供应商，
    真的已经存在就走读回核验那条路，不会覆盖。
    """
    from supply_chain.registration import UNCERTAIN
    acl.require_manager(user, db)
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if t.workflow_version not in {2, 3} or t.status != "approved":
            raise HTTPException(422, "仅已通过的新流程任务需要解除已发送标记")
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).with_for_update().first()
        if not job or job.status not in UNCERTAIN:
            raise HTTPException(409, "只有「外部结果待核验」或「资料冲突」需要人工核对，请刷新后确认")
        if (job.progress or {}).get("lingxing_images_intent"):
            raise HTTPException(409, "商品已经核验存在；请核查图片转存结果，不可按商品不存在重建")
        previous = {"status": job.status, "message": job.message,
                    "supplier_intent": bool((job.progress or {}).get("supplier_intent")),
                    "product_intent": bool((job.progress or {}).get("product_intent"))}
        
        job.progress = {k: v for k, v in (job.progress or {}).items()
                        if k not in {"supplier_intent", "product_intent", "supplier_id", "product_id", "payload", "stage"}}
        job.status, job.attempts, job.next_attempt_at = "queued", 0, None
        job.message = "主管已人工核对领星确实没有这条记录，解除「已发送」标记后重新录入"
        job.updated_at = datetime.now()
        svc.touch(t)
        svc.audit(db, t, user, "registration_intent_cleared", body.reason, job_id=job.id, previous=previous)
    return svc.task_data(t, user, db, True)


def run_writeback(tid, version, user, db):
    
    
    with atomic(db):
        t = locked(tid, user, db, version)
        if t.workflow_version != 1:
            raise HTTPException(422, "新流程使用领星录入任务，不执行历史商品回填")
        if t.status != "approved":
            raise HTTPException(422, "仅已审核通过的结果可回填")
        svc.check_writeback_idle(t)
        c = svc.candidate_for(db, t, t.selected_candidate_id)
        args = (t.sku, dict(c.data), dict((t.source_data or {}).get("expected", {})), svc.name(user))
        t.writeback_status = "running"
        svc.touch(t)
        claim_version = t.version
        svc.audit(db, t, user, "writeback_started")
    result = svc.external_writeback(*args)
    with atomic(db):
        db.expire_all()
        t = acl.task_or_404(tid, user, db, lock=True)
        if t.version == claim_version and t.status == "approved" and t.writeback_status == "running":
            svc.finish_writeback(db, t, user, result)
    return t


def _return_operator(tid, version, reason, user, db, files=()):
    acl.require_manager(user, db)
    with atomic(db):
        t = locked(tid, user, db, version)
        if t.status in svc.TERMINAL:
            raise HTTPException(422, "已结束任务不能退回运营")
        attachment_ids = []
        for filename, data, mime in files:
            a = Asset(task_id=t.id, uploaded_by=user.id, filename=filename, content=data,
                      size=len(data), kind="return_reference", mime=mime)
            db.add(a)
            db.flush()
            attachment_ids.append(a.id)
        t.status = "needs_info"
        if t.workflow_version != 2:
            t.assignee_id = None
        svc.touch(t)
        svc.audit(db, t, user, "return_to_operator", reason,
                  **({"attachment_ids": attachment_ids} if attachment_ids else {}))
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/return-to-operator")
def return_operator(tid: int, body: Reason, user=Depends(acl.access), db: Session = Depends(get_db)):
    return _return_operator(tid, body.version, body.reason, user, db)


@router.post("/tasks/{tid}/return-to-operator/images")
async def return_operator_images(tid: int, version: int = Form(..., ge=1),
                                 reason: str = Form("", max_length=2000),
                                 files: list[UploadFile] = File(...),
                                 user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    if not 1 <= len(files) <= 6:
        raise HTTPException(422, "退回附图每次限 1 至 6 张，每张不超过 5MB")
    content = await _read_asset_files(files, images_only=True)
    return await run_in_threadpool(_return_operator, tid, version,
                                   reason.strip() or "请按附图补充需求", user, db, content)


@router.post("/tasks/{tid}/cancel")
def cancel(tid: int, body: Reason, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        if t.status in svc.TERMINAL:
            raise HTTPException(422, "任务已结束；已通过任务如需更正请撤销审核")
        if not acl.can_cancel(t, user, db):
            raise HTTPException(403, "仅主管或本任务当前采购可取消；采购仅能取消待寻源或待修改的任务")
        t.status, t.completed_at = "cancelled", datetime.now()
        svc.touch(t)
        svc.audit(db, t, user, "cancel", body.reason)
    return svc.task_data(t, user, db, True)


@router.post("/tasks/{tid}/revoke")
def revoke(tid: int, body: Reason, user=Depends(acl.access), db: Session = Depends(get_db)):
    with atomic(db):
        t = locked(tid, user, db, body.version)
        direct = t.workflow_version == direct_import.WORKFLOW
        if direct:
            if not direct_import.can_recover(t, user, db):
                raise HTTPException(403, "运营直接录入仅原提交人可撤回修改")
        else:
            acl.require_manager(user, db)
        if t.status not in {"approved", "rejected"}:
            raise HTTPException(422, "仅已通过或已否决的任务可以撤销审核")
        
        was_approved = t.status == "approved"
        svc.check_writeback_idle(t)
        from supply_chain.bundle import jobs_for_revoke
        bundle_tasks, jobs = jobs_for_revoke(db, t)
        from supply_chain.registration import reversible
        if any(not reversible(job) for job in jobs):
            raise HTTPException(409, "领星录入已进入执行阶段，请先核验外部结果，不能直接撤销")
        for job in jobs:
            if job.status != "cancelled":
                job.status, job.message = "cancelled", "审核已撤销，此版本不再录入领星"
                job.updated_at = datetime.now()
        for child in bundle_tasks[1:]:
            child.status = "cancelled"
            svc.touch(child)
            svc.audit(db, child, user, "bundle_cancel", body.reason, parent_task_id=t.id)
        credit = None
        if was_approved and not direct:
            credit = db.query(Credit).filter_by(task_id=t.id, active_sku=t.sku).with_for_update().first()
            if not credit:
                raise HTTPException(409, "有效绩效记录不一致，请核对")
            credit.active_sku, credit.revoked_at = None, datetime.now()
            credit.revoked_by, credit.revoke_reason = user.id, body.reason
        t.status, t.completed_at = ("needs_info" if direct else "returned"), None
        t.writeback_status = "needs_review" if t.workflow_version == 1 and was_approved else "not_ready"
        t.writeback_message = "已撤销审核；已回填的商品资料未自动撤回，请主管核对" if t.workflow_version == 1 and was_approved else None
        svc.touch(t)
        svc.audit(db, t, user, "revoke" if was_approved else "revoke_reject", body.reason,
                  credit_id=credit.id if credit else None, previous_writeback_not_reverted=was_approved)
    return svc.task_data(t, user, db, True)


@router.get("/my-summary")
def my_summary(user=Depends(acl.access), db: Session = Depends(get_db), preview_user_id: int | None = None):
    if preview_user_id is not None:
        target = acl.preview_user(preview_user_id, user, db)
    else:
        if not acl.sourcing(user, db):
            raise HTTPException(403, "仅供应链在职寻源人员可查看个人汇总")
        target = user
    return svc.personal_summary(db, target.id)


@router.get("/performance")
def performance(month: str = Query(default="", max_length=7), user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    return svc.performance(db, month or date.today().strftime("%Y-%m"))


@router.get("/assignment-progress")
def assignment_progress(week_start: date, assignee_id: int | None = Query(None, ge=1),
                        user=Depends(acl.access), db: Session = Depends(get_db)):
    acl.require_manager(user, db)
    from supply_chain.assignment_progress import collect
    return collect(db, week_start, assignee_id=assignee_id)


@router.get("/reference")
def reference(user=Depends(acl.access)):
    if not REFERENCE.is_file():
        raise HTTPException(503, "费用参考文件未部署，请联系管理员")
    return Response(REFERENCE.read_bytes(), media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="fba-eu-20260417.pdf"', "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
