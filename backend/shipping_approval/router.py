"""Local preview is always separate from gated, explicitly confirmed external writes."""
from datetime import date
import hashlib
import logging
from uuid import uuid4
from urllib.parse import quote
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, inspect, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer
from sqlalchemy.orm.exc import StaleDataError
from auth.utils import is_admin
from auth.dependencies import get_current_active_user
from database import get_db
from restock_board.supply_jobs import now_cn
from restock_board.supply_dispatch import identity
from restock_board import supply_dispatch_feishu as fs
from . import sources, dedup, receipts
from .models import ShippingApprovalBatch as Batch, ShippingApprovalPlan as Plan, ShippingApprovalClaim
from .schemas import BatchInput, ApprovalOptions, Execute
from .settings import SOURCES, effective_settings, source_enabled

router = APIRouter(prefix="/api/shipping-approval", tags=["直出发货计划审批"])
log = logging.getLogger(__name__)


def settings(user, db, *, source=None, required=False):
    cfg = effective_settings(db)
    enabled = bool(cfg.get("approval_code") and
                   any(source_enabled(cfg, s) for s in ([source] if source else SOURCES[1:])))
    allowed = str(user.id) in {str(i) for i in cfg.get("direct_export_user_ids", [])}
    if required:
        if not enabled:
            raise HTTPException(503, "正式审批未开启，仅可生成预览和下载附件")
        if not allowed:
            raise HTTPException(403, "当前账号未获准提交直出发货审批")
    return cfg, enabled and allowed


def ready(db):
    tables = inspect(db.connection())
    if not all(tables.has_table(m.__tablename__) for m in (Batch, Plan, ShippingApprovalClaim)):
        raise HTTPException(503, "发货审批留档表未就绪，请完成部署迁移149")


def commit(db):
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "本计划已有并发操作或重复提交，请刷新读取原记录") from None


def plans_for(db, batch):
    return db.query(Plan).options(defer(Plan.file_data)).filter_by(batch_id=batch.id).order_by(Plan.position).all()


def batch_for(db, user, batch_id, *, lock=True, records_only=False):
    ready(db)
    query = db.query(Batch).filter_by(id=batch_id)
    row = (query.with_for_update() if lock else query).populate_existing().first()
    if row is None:
        raise HTTPException(404, "审批批次不存在或不属于当前账号")
    if row.owner_id != user.id:
        from .history import attempted
        if not (records_only and is_admin(user) and db.query(Plan.id).filter(
                Plan.batch_id == row.id, attempted(Plan)).first()):
            raise HTTPException(404, "审批批次不存在或不属于当前账号")
        sources.PERMISSIONS[row.source](user, db)
        return row
    sources.authorize(row.source, row.source_input, user, db, plans_for(db, row))
    return row


def require_erp_note(note):
    value = (note or "").strip()
    if not value:
        raise HTTPException(422, "请填写 ERP 备注")
    return value


def output(plan):
    result = plan.result
    if plan.status == "succeeded" and (plan.instance_code or "").strip():
        result = {**(result or {}), "instance_code": plan.instance_code}
    return {"id": plan.id, "position": plan.position, "status": plan.status, "version": plan.version,
            "preview": plan.payload, "file_hash": plan.file_hash, "result": result}


def batch_output(db, batch, user):
    _, enabled = settings(user, db, source=batch.source)
    plans = plans_for(db, batch)
    applicant = user.full_name or user.username
    if batch.owner_id != user.id:
        from .history import attempted
        plans = db.query(Plan).options(defer(Plan.file_data)).filter(
            Plan.batch_id == batch.id, attempted(Plan)).order_by(Plan.position).all()
        applicant = next((p.payload.get("applicant") for p in plans if p.payload.get("applicant")),
                         f"原账号 #{batch.owner_id}")
        enabled = False
    return {"id": batch.id, "source": batch.source, "enabled": enabled,
            "applicant": applicant,
            "plan_date": batch.source_input.get("plan_date") or now_cn().date().isoformat(),
            "product_attribute": batch.source_input.get("product_attribute", ""),
            "plans": [output(p) for p in plans]}


@router.post("/batches")
def create_batch(body: BatchInput, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    ready(db)
    parsed = sources.authorize(body.source, body.source_input, user, db)
    data = parsed.model_dump(mode="json")
    existing = db.get(Batch, str(body.request_id))
    if existing:
        row = batch_for(db, user, existing.id)
        if row.source != body.source or row.source_input != data:
            raise HTTPException(409, "同一批次请求内容已变化，请重新生成")
        return batch_output(db, row, user)
    row = Batch(id=str(body.request_id), owner_id=user.id, source=body.source, source_input=data)
    db.add(row)
    commit(db)
    return batch_output(db, row, user)


@router.get("/batches")
def recent(source: Literal["restock", "merchandising", "stock_check"] | None = None,
           submitted_only: bool = False, created_only: bool = False, recovery_only: bool = False,
           with_plans: bool = False,
           user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    ready(db)
    query = db.query(Batch.id, Batch.source, Batch.created_at)
    if not (is_admin(user) and (submitted_only or created_only) and not recovery_only):
        query = query.filter(Batch.owner_id == user.id)
    if source:
        sources.PERMISSIONS[source](user, db)
        query = query.filter(Batch.source == source)
    if submitted_only or recovery_only:
        from .history import attempted
        query = query.filter(db.query(Plan.id).filter(
            Plan.batch_id == Batch.id, attempted(Plan)).exists())
    if created_only:
        query = query.filter(db.query(Plan.id).filter(
            Plan.batch_id == Batch.id, Plan.status == "succeeded",
            or_(func.trim(Plan.instance_code) != "",
                func.trim(Plan.result["instance_code"].as_string()) != "")).exists())
    if recovery_only:
        query = query.filter(db.query(Plan.id).filter(
            Plan.batch_id == Batch.id, Plan.status != "succeeded").exists())
    rows = query.order_by(Batch.created_at.desc(), Batch.id.desc()).limit(30).all()
    records = [{"id": r.id, "source": r.source, "created_at": r.created_at} for r in rows]
    if with_plans and (submitted_only or created_only) and not recovery_only:
        from .history import attempted
        
        fields = ("store", "country", "warehouse", "ship_date", "lane", "file_name", "applicant",
                  "department_name", "approval_name", "note", "transfer_note", "lines")
        columns = [Plan.payload[key].label(key) for key in fields]
        query = db.query(Plan.id, Plan.batch_id, Plan.position, Plan.status, Plan.version, Plan.file_hash,
                         func.coalesce(func.nullif(func.trim(Plan.instance_code), ""),
                                       Plan.result["instance_code"].as_string()).label("instance_code"),
                         Plan.result["note"].label("result_note"),
                         Plan.result["serial_number"].label("serial_number"), *columns).filter(
            Plan.batch_id.in_([r.id for r in rows]), attempted(Plan))
        if created_only:
            query = query.filter(Plan.status == "succeeded", or_(
                func.trim(Plan.instance_code) != "", func.trim(Plan.result["instance_code"].as_string()) != ""))
        grouped = {r.id: [] for r in rows}
        for plan in query.order_by(Plan.position).all():
            grouped[plan.batch_id].append({"id": plan.id, "position": plan.position,
                "status": plan.status, "version": plan.version, "file_hash": plan.file_hash,
                "preview": {key: getattr(plan, key) for key in fields},
                "result": {"note": plan.result_note, "instance_code": plan.instance_code,
                           "serial_number": plan.serial_number}})
        for record in records:
            record["plans"] = grouped[record["id"]]
    return records


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str, records_only: bool = False,
              user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return batch_output(db, batch_for(db, user, batch_id, lock=False, records_only=records_only), user)


@router.post("/batches/{batch_id}/stock-links")
def stock_links(batch_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch = batch_for(db, user, batch_id)
    if batch.source != "stock_check":
        raise HTTPException(422, "此入口仅用于批量库存查询来源的发货审批")
    request = sources.parse(batch.source, batch.source_input)
    target = request.export_store_id or request.store_ids[0]
    store = sources.stock._store_scope([target], user, db)[1][0]
    payload = {"store": store, "skus": [i.sku for i in request.items if i.planned > 0]}
    actor = sources.stock._who(user)
    
    db.rollback()
    return sources.stock._engine(sources.stock.engine.query_links, payload, requested_by=actor)


@router.post("/batches/{batch_id}/preview")
def preview(batch_id: str, body: ApprovalOptions, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch = batch_for(db, user, batch_id, lock=False)
    version = batch.version
    previous = plans_for(db, batch)
    if any(p.status not in ("draft", "prepared") or p.result for p in previous):
        raise HTTPException(409, "本批已有提交尝试，请读取原结果，不能覆盖附件")
    if body.ship_date < now_cn().date():
        raise HTTPException(422, "发货日期不能早于今天")
    cfg, enabled = settings(user, db, source=batch.source)
    if enabled:
        require_erp_note(body.note)
    generated = sources.generate(batch.source, batch.source_input, body, user, db)
    batch = batch_for(db, user, batch_id)
    previous = plans_for(db, batch)
    if version != batch.version or any(p.status not in ("draft", "prepared") or p.result for p in previous):
        raise HTTPException(409, "本批审批状态已变化，请刷新后再核对")
    cfg, enabled = settings(user, db, source=batch.source)
    if enabled:
        require_erp_note(body.note)
    metadata = {"applicant": user.full_name or user.username, "approval_name": cfg.get("approval_name", ""),
                "approval_code": cfg.get("approval_code", ""), "department_name": "尚未核验"}
    if enabled:
        uid, department = identity(user, cfg)
        definition_hash = (fs.definition(fs.token(), cfg["approval_code"], require_transfer_note=True)
                           if any(item.get("transfer_note") for item in generated)
                           else fs.definition(fs.token(), cfg["approval_code"]))
        metadata.update(user_id=uid, department_id=department,
                        department_name=cfg.get("operator_department_names", {}).get(str(user.id)) or department,
                        definition_hash=definition_hash)
    fingerprints = set()
    for index, item in enumerate(generated):
        data = item.pop("file_data")
        
        payload = {**body.model_dump(mode="json"), **item, **metadata}
        key = dedup.fingerprint(payload)
        if key in fingerprints:
            raise HTTPException(409, "本批存在相同店铺、方式、商品数量的重复分票，请先核对")
        fingerprints.add(key)
        row = previous[index] if index < len(previous) else Plan(id=str(uuid4()), batch_id=batch.id, position=index)
        payload["file_name"] = f"发货计划-{payload['store']}-{body.ship_date}-{row.id[:8]}.xlsx"
        row.payload, row.file_data, row.file_hash = payload, data, hashlib.sha256(data).hexdigest()
        row.status, row.result, row.updated_at = "prepared" if enabled else "draft", {}, now_cn()
        db.add(row)
    for row in previous[len(generated):]:
        db.delete(row)
    batch.version += 1
    commit(db)
    return batch_output(db, batch, user)


def plan_for(db, user, plan_id, *, lock=True, records_only=False):
    ready(db)
    row = db.get(Plan, plan_id)
    if row is None:
        raise HTTPException(404, "计划不存在")
    batch = batch_for(db, user, row.batch_id, lock=lock, records_only=records_only)
    if batch.owner_id != user.id:
        from .history import attempted
        if not db.query(Plan.id).filter(Plan.id == row.id, attempted(Plan)).first():
            raise HTTPException(404, "提交记录不存在")
    query = db.query(Plan).filter_by(id=plan_id)
    row = (query.with_for_update() if lock else query).populate_existing().first()
    if row is None:
        raise HTTPException(404, "计划不存在")
    return batch, row


def attachment(row):
    if hashlib.sha256(row.file_data).hexdigest() != row.file_hash:
        raise HTTPException(409, "留档附件校验失败，请核对原文件")
    return row.file_data


def check_receipt(db, row, code):
    from restock_board.supply_shipping import approval_claims
    if approval_claims(db).get(code) or db.query(Plan.id).filter(Plan.instance_code == code, Plan.id != row.id).first():
        raise HTTPException(409, "审批回执已关联其他发货计划，请核对原记录")


@router.get("/plans/{plan_id}/file")
def download(plan_id: str, records_only: bool = False,
             user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    _, row = plan_for(db, user, plan_id, lock=False, records_only=records_only)
    return Response(attachment(row), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row.payload["file_name"]),
                             "Cache-Control": "no-store"})


@router.post("/plans/{plan_id}/execute")
def execute(plan_id: str, body: Execute, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch, row = plan_for(db, user, plan_id, lock=False)
    cfg, _ = settings(user, db, source=batch.source, required=True)  
    if row.status in ("submitting", "unknown", "succeeded"):
        return output(row)
    if row.status != "prepared" or row.version != body.version or not body.confirmed:
        raise HTTPException(409, "请重新预览并明确确认附件与审批信息")
    others = plans_for(db, batch)
    if any(p.position < row.position and p.status != "succeeded" for p in others):
        raise HTTPException(409, "请先核对上一张计划的提交结果，再继续本批")
    frozen = row.payload
    p = frozen
    if not (p.get("note") or "").strip():
        
        p = {**p, "note": require_erp_note(body.missing_erp_note)}
    if (p["ship_date"] < now_cn().date().isoformat() or p["approval_code"] != cfg["approval_code"] or
            identity(user, cfg) != (p.get("user_id"), p.get("department_id"))):
        raise HTTPException(409, "发货日期、发起人或审批配置已变化，请重新预览")
    data = attachment(row)
    file_hash = row.file_hash
    sources.revalidate(batch.source, p, user, db)
    
    
    batch, row = plan_for(db, user, plan_id)
    cfg, _ = settings(user, db, source=batch.source, required=True)
    if row.status in ("submitting", "unknown", "succeeded"):
        return output(row)
    if (row.status != "prepared" or row.version != body.version or row.payload != frozen
            or row.file_hash != file_hash or p["ship_date"] < now_cn().date().isoformat()
            or p["approval_code"] != cfg["approval_code"]
            or identity(user, cfg) != (p.get("user_id"), p.get("department_id"))):
        raise HTTPException(409, "发货计划或审批配置已变化，请重新预览")
    dedup.check_history(db, p)
    access = fs.token()
    current_definition = (fs.definition(access, cfg["approval_code"], require_transfer_note=True)
                          if p.get("transfer_note") else fs.definition(access, cfg["approval_code"]))
    if current_definition != p["definition_hash"]:
        raise HTTPException(409, "审批定义已变化，请重新预览")
    try:
        dedup.reserve(db, p, "direct:" + row.id)
        row.payload = p
        row.status, row.updated_at = "submitting", now_cn()
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "相同计划已有并发提交，请读取原结果") from None
    try:
        file_code = fs.upload(access, p["file_name"], data)
    except Exception:
        row.status, row.result = "prepared", {"note": "附件上传未完成，未创建审批；核对后可重试本票"}
        row.updated_at = now_cn()
        commit(db)
        return output(row)
    try:
        row.result = {"attachment_code": file_code}
        commit(db)
        code = fs.create(access, p, plan_id, file_code)
        if not isinstance(code, str) or not code:
            raise ValueError("missing receipt")
        check_receipt(db, row, code)
        row.instance_code = code
        row.status, row.result = "succeeded", {**row.result, "instance_code": code}
        row.updated_at = now_cn()
        commit(db)
    except fs.CreateRejected as exc:
        db.rollback()
        db.refresh(row)
        if row.status != "succeeded":
            row.status, row.result = "prepared", {"failure_stage": "create", "note": exc.detail}
            row.updated_at = now_cn()
            commit(db)
    except Exception as exc:
        db.rollback()
        db.refresh(row)
        if row.status != "succeeded":
            note = exc.detail if isinstance(exc, HTTPException) else "提交结果待核实，只能查询原结果，不会自动重发"
            row.status = "unknown"
            row.result = {**row.result, "note": note}
            row.updated_at = now_cn()
            commit(db)
            log.warning("shipping create unconfirmed request=%s reason=%s", plan_id, type(exc).__name__)
    else:
        receipts.remember_number(db, row, access, code, p)
    return output(row)


@router.post("/plans/{plan_id}/recover")
def recover(plan_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch, row = plan_for(db, user, plan_id)
    settings(user, db, source=batch.source, required=True)
    if row.status == "succeeded" and row.instance_code and not row.result.get("serial_number"):
        code, payload = row.instance_code, row.payload
        db.rollback()
        number = receipts.read_number(fs.token(), code, payload)
        batch, row = plan_for(db, user, plan_id)
        settings(user, db, source=batch.source, required=True)
        if row.status != "succeeded" or row.instance_code != code:
            raise HTTPException(409, "原提交结果已变化，请刷新记录。")
        row.result = {**row.result, "serial_number": number}
        commit(db)
        return output(row)
    if row.status not in ("submitting", "unknown"):
        return output(row)
    db.rollback()
    data = fs.recover(fs.token(), plan_id)
    batch, row = plan_for(db, user, plan_id)
    settings(user, db, source=batch.source, required=True)
    if row.status not in ("submitting", "unknown"):
        return output(row)
    if (not data.get("instance_code") or data.get("approval_code") != row.payload["approval_code"] or
            (data.get("uuid") and str(data["uuid"]).lower() != plan_id.lower()) or
            data.get("user_id") != row.payload["user_id"]):
        raise HTTPException(409, "原提交结果尚未确认或身份不匹配，不能重发")
    check_receipt(db, row, data["instance_code"])
    row.instance_code = data["instance_code"]
    result = {k: v for k, v in row.result.items() if k not in ("note", "failure_stage")}
    row.status, row.result = "succeeded", {**result, "instance_code": data["instance_code"],
                                          "serial_number": data.get("serial_number")}
    row.updated_at = now_cn()
    commit(db)
    return output(row)
