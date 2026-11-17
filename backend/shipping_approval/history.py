"""管理员提交台账；列表与详情只读留档，补查编号只读取已确认的飞书实例。"""
from datetime import date, datetime, time
import hashlib
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import String, and_, case, cast, func, inspect, literal, or_, select, union_all
from sqlalchemy.orm import defer

from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from restock_board.supply_dispatch_models import RestockDispatch
from restock_board.supply_dispatch_feishu import PREFERENCES
from restock_board.supply_ticket_models import SupplyTicket
from restock_board import supply_dispatch_feishu as fs
from .models import ShippingApprovalBatch as Batch, ShippingApprovalPlan as Plan
from .receipts import read_number

router = APIRouter(prefix="/submissions")
Kind = Literal["direct", "tracking"]
Source = Literal["merchandising", "restock", "stock_check", "tracking"]
Status = Literal["succeeded", "unknown", "submitting", "upload_failed", "create_failed"]


def ready(db):
    tables = inspect(db.connection())
    if not all(tables.has_table(model.__tablename__) for model in (Batch, Plan, RestockDispatch)):
        raise HTTPException(503, "审批提交记录表未就绪，请完成部署迁移142及149")


def attempted(model):
    return or_(model.status.in_(("submitting", "unknown", "succeeded")),
               and_(model.status == "prepared", model.result["note"].as_string().isnot(None)))


def submission_query():
    queries = []
    for model, kind, record_id, source, owner_id, request_id, instance_code in (
        (Plan, "direct", Plan.id, Batch.source, Batch.owner_id, Plan.id, Plan.instance_code),
        (RestockDispatch, "tracking", cast(RestockDispatch.ticket_id, String), literal("tracking"),
         RestockDispatch.owner_id, RestockDispatch.request_id, RestockDispatch.result["instance_code"].as_string()),
    ):
        p = model.payload
        query = select(
            literal(kind).label("kind"), record_id.label("record_id"), source.label("source"),
            owner_id.label("owner_id"), request_id.label("request_id"),
            func.coalesce(p["applicant"].as_string(), User.full_name, cast(owner_id, String)).label("applicant"),
            p["store"].as_string().label("store"), p["ship_date"].as_string().label("ship_date"),
            p["lane"].as_string().label("lane"), p["file_name"].as_string().label("file_name"),
            case((and_(model.status == "prepared", model.result["failure_stage"].as_string() == "create"), "create_failed"),
                 (model.status == "prepared", "upload_failed"), else_=model.status).label("status"),
            instance_code.label("instance_code"), model.result["serial_number"].as_string().label("serial_number"),
            model.updated_at.label("updated_at"),
        ).select_from(model)
        if kind == "direct":
            query = query.join(Batch, Batch.id == Plan.batch_id)
        queries.append(query.outerjoin(User, User.id == owner_id).where(attempted(model)))
    return union_all(*queries).subquery()


@router.get("")
def list_submissions(response: Response, source: Source | None = None, status: Status | None = None,
                     keyword: str = Query("", max_length=100), start_date: date | None = None,
                     end_date: date | None = None, page: int = Query(1, ge=1),
                     page_size: int = Query(20, ge=1, le=50),
                     user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    ready(db)
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "开始日期不能晚于结束日期")
    records = submission_query()
    query = select(records)
    if source:
        query = query.where(records.c.source == source)
    if status:
        query = query.where(records.c.status == status)
    if keyword.strip():
        query = query.where(or_(*(column.icontains(keyword.strip(), autoescape=True) for column in (
            records.c.applicant, records.c.store, records.c.file_name, records.c.instance_code,
            records.c.serial_number, records.c.request_id, records.c.record_id))))
    if start_date:
        query = query.where(records.c.updated_at >= datetime.combine(start_date, time.min))
    if end_date:
        query = query.where(records.c.updated_at <= datetime.combine(end_date, time.max))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(records.c.updated_at.desc(), records.c.kind, records.c.record_id)
                      .offset((page - 1) * page_size).limit(page_size)).mappings().all()
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}


def record_for(db, kind, record_id):
    ready(db)
    if kind == "direct":
        row = db.query(Plan).options(defer(Plan.file_data, raiseload=True)).filter(
            Plan.id == record_id, attempted(Plan)).first()
    else:
        try:
            ticket_id = int(record_id)
        except ValueError:
            raise HTTPException(404, "提交记录不存在") from None
        if not -(2 ** 63) <= ticket_id < 2 ** 63:
            raise HTTPException(404, "提交记录不存在")
        row = db.query(RestockDispatch).filter(RestockDispatch.ticket_id == ticket_id,
                                              attempted(RestockDispatch)).first()
    if row is None:
        raise HTTPException(404, "提交记录不存在")
    return row


@router.get("/{kind}/{record_id}")
def submission_detail(kind: Kind, record_id: str, response: Response,
                      user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    row = record_for(db, kind, record_id)
    p, result = row.payload, row.result or {}
    batch = db.get(Batch, row.batch_id) if kind == "direct" else None
    owner_id = batch.owner_id if batch else row.owner_id
    owner = db.get(User, owner_id)
    ticket = None
    if kind == "tracking" and row.ticket_id < 0 and inspect(db.connection()).has_table(SupplyTicket.__tablename__):
        ticket = db.query(SupplyTicket).options(defer(SupplyTicket.file_data, raiseload=True)).filter_by(id=-row.ticket_id).first()
    lines = p.get("lines", []) if kind == "direct" else (ticket.payload.get("lines", []) if ticket else [])
    profile = PREFERENCES.get(p.get("approval_code"))
    preference_label = p.get("transport_preference_label") or (
        profile[1].get(p.get("transport_preference"), (None, None))[1] if profile else None)
    return {
        "kind": kind, "record_id": record_id, "source": batch.source if batch else "tracking",
        "owner_id": owner_id, "applicant": p.get("applicant") or (owner.full_name if owner else f"原账号 #{owner_id}"),
        "status": ("create_failed" if result.get("failure_stage") == "create" else "upload_failed")
                  if row.status == "prepared" else row.status,
        "updated_at": row.updated_at, "request_id": row.id if batch else row.request_id,
        "instance_code": row.instance_code if batch else result.get("instance_code"),
        "serial_number": result.get("serial_number"),
        "batch_id": batch.id if batch else None, "ticket_id": row.ticket_id if not batch else None,
        "file_hash": row.file_hash if batch else (ticket.file_hash if ticket else None),
        **{key: p.get(key) for key in ("department_name", "approval_name", "store", "country", "lane", "ship_date",
                                      "file_name", "battery", "transport_preference", "product_attribute",
                                      "requirements", "note", "transfer_note")},
        "transport_preference_label": preference_label,
        "quantity": sum(line.get("quantity", 0) for line in lines) if batch else p.get("quantity"),
        "feedback": result.get("note") if row.status != "succeeded" else None, "ledger_status": result.get("ledgerStatus"),
        "ledger_error": result.get("ledgerError"),
        "lines": [{"sku": line.get("sku"), "msku": line.get("msku"), "fnsku": line.get("fnsku"),
                   "name": line.get("name"), "quantity": line.get("quantity", line.get("qty"))} for line in lines],
    }


@router.post("/{kind}/{record_id}/number")
def lookup_number(kind: Kind, record_id: str, user=Depends(require_admin), db=Depends(get_db)):
    row = record_for(db, kind, record_id)
    code = row.instance_code if kind == "direct" else row.result.get("instance_code")
    if row.status != "succeeded" or not code:
        raise HTTPException(409, "尚未确认创建审批，请发起人先查询原提交结果。")
    if row.result.get("serial_number"):
        return {"serial_number": row.result["serial_number"]}
    payload = row.payload
    db.rollback()  
    number = read_number(fs.token(), code, payload)
    row = record_for(db, kind, record_id)
    current_code = row.instance_code if kind == "direct" else row.result.get("instance_code")
    if row.status != "succeeded" or current_code != code:
        raise HTTPException(409, "提交记录已变化，请刷新后重新查询。")
    from .router import commit
    row.result = {**row.result, "serial_number": number}
    commit(db)
    return {"serial_number": number}


@router.get("/{kind}/{record_id}/file")
def submission_file(kind: Kind, record_id: str, user=Depends(require_admin), db=Depends(get_db)):
    row = record_for(db, kind, record_id)
    if kind == "tracking":
        if row.ticket_id < 0:
            from restock_board.supply_portal_shipping import attachment
            response = attachment(db, row.ticket_id)
        else:
            from restock_board.supply_shipping import download
            response = download(row.ticket_id, user, db)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    db.refresh(row, ["file_data"])
    if hashlib.sha256(row.file_data).hexdigest() != row.file_hash:
        raise HTTPException(409, "留档附件校验失败，请核对原文件")
    return Response(row.file_data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row.payload["file_name"], safe=""),
                             "Cache-Control": "private, no-store"})
