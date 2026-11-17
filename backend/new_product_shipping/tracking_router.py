"""Portal work ledger, using fresh scoped ERP evidence without ERP writes."""
import hashlib
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from mwkj2_api.inventory_router import _get_engine, _resolve_restock_operator_scope, _resolve_sid_filter
from .schemas import PlanRequest
from .service import load_filter_options, pending_purchase_rows, resolve_destination
from .signed_evidence import load_signed_orders
from .tracking_evidence import load_tracking_evidence
from .tracking_models import ShippingTrackLink
from .tracking_plan import confirm_sources, propose_items
from .tracking_schemas import BatchCreate, EvidenceRequest, LinkCreate, LinkDates, LinkDelete
from . import tracking_store as store

router = APIRouter(prefix="/tracking")


def destination_for(conn, db, user, operator, sid):
    names = _resolve_restock_operator_scope(user, db)
    if operator and names is not None and operator not in names:
        raise HTTPException(403, "无权查看该运营的发货批次")
    sids = _resolve_sid_filter(user, db, conn)
    if sids is not None and sid not in sids:
        raise HTTPException(403, "无权查看该店铺的发货批次")
    return resolve_destination(load_filter_options(conn, sids, names), operator, sid, required=True)


def authorized_destination(db, user, operator, sid):
    try:
        with _get_engine().connect() as conn:
            return destination_for(conn, db, user, operator, sid)
    except SQLAlchemyError:
        raise HTTPException(503, "店铺权限数据暂不可用，请稍后重试")


def authorized_batch(db, user, batch_id):
    batch = store.get_batch(db, user.id, batch_id)
    destination = authorized_destination(db, user, batch.operator, batch.sid)
    if destination["operator"] != batch.operator or destination["name"] != batch.shop:
        raise HTTPException(409, "店铺归属已变化，请先核查批次关联")
    return batch, destination


def preview_items(payload, user, db):
    from .router import candidates

    rows = candidates(user, db, payload.operator, payload.shop_sid, payload.skus, payload.source)
    selected_skus = sorted({row["sku"] for row in rows if row["key"] in {choice.key for choice in payload.selections}})
    try:
        with _get_engine().connect() as conn:
            destination = destination_for(conn, db, user, payload.operator, payload.shop_sid)
            purchases = pending_purchase_rows(conn, destination, skus=selected_skus) if selected_skus else []
            signed = load_signed_orders(conn, db, user.id, sorted({row["order_sn"] for row in purchases}))
    except SQLAlchemyError:
        raise HTTPException(503, "采购来源暂不可用，请稍后重试")
    return destination, propose_items(rows, payload.selections, purchases, signed, payload.channel)


def evidence_for(db, user, batch, destination, days=365):
    try:
        with _get_engine().connect() as conn:
            result = load_tracking_evidence(conn, destination, list(dict.fromkeys(item["sku"] for item in batch.items)), days=days)
    except SQLAlchemyError:
        raise HTTPException(503, "正式发货执行记录暂不可用，请稍后重试")
    ids = [item["source_line_id"] for item in result["items"]]
    bound = {line for (line,) in db.query(ShippingTrackLink.source_line_id).filter(
        ShippingTrackLink.source_line_id.in_(ids)).all()} if ids else set()
    for item in result["items"]:
        item["linked"] = item["source_line_id"] in bound
    result["batch"] = store.serialize_batch(db, batch, result)
    return result


@router.post("/preview")
def preview(payload: PlanRequest, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    _, items = preview_items(payload, user, db)
    return {"ready": store.ready(db), "items": items,
            "message": "来源是计划关联建议，保存前请确认；保存不锁定或扣减ERP库存"}


@router.post("/batches")
def create(payload: BatchCreate, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    request_hash = hashlib.sha256(json.dumps(payload.model_dump(mode="json"), sort_keys=True,
                                               ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    previous = store.replay_batch(db, user.id, payload.request_key, request_hash)
    if previous is not None:
        authorized_batch(db, user, previous.id)
        return store.serialize_batch(db, previous)
    destination, items = preview_items(payload, user, db)
    items = confirm_sources(items, payload.items)
    return store.create_batch(db, user.id, {
        "name": payload.name, "operator": destination["operator"], "sid": destination["sid"],
        "shop": destination["name"], "plan_date": payload.plan_date, "items": items,
        "request_key": payload.request_key, "request_hash": request_hash,
    })


@router.get("/batches")
def batches(operator: str = Query(default="", max_length=120), shop_sid: str = Query(min_length=1, max_length=80),
            user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    destination = authorized_destination(db, user, operator, shop_sid)
    if not store.ready(db):
        return {"ready": False, "items": [], "message": "发货批次存储尚未升级，请按正常部署流程应用138号迁移"}
    items = store.list_batches(db, user.id, destination["sid"])
    
    return {"ready": True, "items": [batch for batch in items
                                      if batch["operator"] == destination["operator"] and batch["shop"] == destination["name"]]}


@router.get("/batches/{batch_id}")
def detail(batch_id: int, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch, _ = authorized_batch(db, user, batch_id)
    return store.serialize_batch(db, batch)


@router.post("/batches/{batch_id}/evidence")
def evidence(batch_id: int, payload: EvidenceRequest,
             user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch, destination = authorized_batch(db, user, batch_id)
    return evidence_for(db, user, batch, destination, payload.days)


@router.post("/batches/{batch_id}/links")
def link(batch_id: int, payload: LinkCreate, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    batch, destination = authorized_batch(db, user, batch_id)
    current = evidence_for(db, user, batch, destination)
    if not current["available"]:
        raise HTTPException(503, "正式发货记录无法核实，暂不能新增关联")
    store.link_plan(db, batch, payload.model_dump(), current, user_id=user.id)
    for item in current["items"]:
        if item["source_line_id"] == payload.source_line_id:
            item["linked"] = True
    return store.serialize_batch(db, batch, current)


@router.patch("/links/{link_id}")
def dates(link_id: int, payload: LinkDates, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    link = db.get(ShippingTrackLink, link_id) if store.ready(db) else None
    if link is None:
        raise HTTPException(404, "发货关联不存在")
    batch, destination = authorized_batch(db, user, link.batch_id)
    current = evidence_for(db, user, batch, destination)
    record = next((item for item in current["items"] if item["source_line_id"] == link.source_line_id), None)
    if record and record.get("packed_at") and payload.dispatch_date:
        if payload.dispatch_date < datetime.fromisoformat(record["packed_at"]).date():
            raise HTTPException(422, "交运日期不能早于已核实的打包完成日期")
    store.update_link(db, batch, link_id, payload.model_dump(exclude_unset=True), user_id=user.id)
    return store.serialize_batch(db, batch, current)


@router.delete("/links/{link_id}")
def unlink(link_id: int, payload: LinkDelete, user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    link = db.get(ShippingTrackLink, link_id) if store.ready(db) else None
    if link is None:
        raise HTTPException(404, "发货关联不存在")
    batch, destination = authorized_batch(db, user, link.batch_id)
    current = evidence_for(db, user, batch, destination)
    source_id = link.source_line_id
    store.unlink_plan(db, batch, link_id, payload.model_dump(), user_id=user.id)
    for item in current["items"]:
        if item["source_line_id"] == source_id:
            item["linked"] = False
    return dict(store.serialize_batch(db, batch, current), unlinked_source_line_id=source_id)
