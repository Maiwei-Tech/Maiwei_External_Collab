"""按首次下发日期组织固定工作清单；不复制任务、不写外部系统。"""
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import csv
import io
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, func, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from auth.models import User
from database import get_db
from restock_board.supply_access import permission, resolve_scope
from restock_board.supply_batch_models import RestockTrackBatch as Batch, RestockTrackBatchItem as Item
from restock_board.supply_decisions import now_cn
from restock_board.supply_tracking import URGENCY_ORDER
from restock_board.supply_tracking_models import RestockTrackTask as Task, RestockTrackEvent as Event

router = APIRouter(prefix="/batches", tags=["备货工作批次"])
PRIORITIES = {"优先": 0, "正常": 1, "靠后": 2}


class BatchRange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    startDate: date
    endDate: date
    includeBacklog: bool = False
    store: str = Field(default="", max_length=100)
    owner: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def dates(self):
        if self.endDate < self.startDate or self.endDate > now_cn().date():
            raise ValueError("结束日期不能早于开始日期，也不能晚于今天（北京时间）")
        return self


class MemberInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    taskId: int = Field(gt=0, strict=True)
    version: int = Field(gt=0, strict=True)


class CreateBatch(BatchRange):
    name: str = Field(min_length=1, max_length=100)
    requestKey: UUID
    items: list[MemberInput] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_tasks(self):
        if len({i.taskId for i in self.items}) != len(self.items):
            raise ValueError("同一批次不能重复加入一个任务")
        return self


class Arrangement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(gt=0, strict=True)
    priority: Literal["优先", "正常", "靠后"]
    note: str = Field(default="", max_length=1000)


class ArchiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0, strict=True)
    archived: bool


def ready(db):
    inspector = inspect(db.get_bind())
    return all(inspector.has_table(m.__tablename__) for m in (Batch, Item))


def require_ready(db):
    if not ready(db):
        raise HTTPException(503, "备货批次尚未随发版建立数据表；已有任务仍可查看")


def get_batch(db, scope, batch_id, *, lock=False):
    query = db.query(Batch).filter(Batch.id == batch_id)
    if not scope.admin:
        query = query.filter(Batch.created_by == scope.user_id)
    batch = (query.with_for_update() if lock else query).first()
    if batch is None:
        raise HTTPException(404, "批次不存在或不在你的可见范围内")
    return batch


def candidates(db, scope, body):
    query = scope.query(db.query(Task)).filter(
        Task.closed_at.is_(None),
        Task.opened_at < datetime.combine(body.endDate + timedelta(days=1), time.min),
    )
    if not body.includeBacklog:
        query = query.filter(Task.opened_at >= datetime.combine(body.startDate, time.min))
    if body.store:
        query = query.filter(Task.store_name == body.store)
    if body.owner:
        query = query.filter(Task.owner_name == body.owner)
    if not scope.admin:
        
        if scope.readonly:
            raise HTTPException(403, "当前账号仅可查看，不能创建批次")
        query = query.filter(Task.owner_user_id == scope.user_id, Task.sid.in_(scope.writable_sids))
    return query


def item_out(item, task, scope, batch):
    return {"priority": item.priority, "note": item.note, "version": item.version,
            "canEdit": batch.archived_at is None and scope.can_write(task),
            "updatedAt": item.updated_at.isoformat()}


def batch_out(db, scope, batch):
    
    counts = dict(scope.query(db.query(Task)).join(Item, Item.task_id == Task.id)
                  .filter(Item.batch_id == batch.id)
                  .with_entities(Task.closed_at.isnot(None), func.count())
                  .group_by(Task.closed_at.isnot(None)).all())
    return {"id": batch.id, "name": batch.name, "startDate": str(batch.start_date),
            "endDate": str(batch.end_date), "includeBacklog": batch.include_backlog,
            "store": batch.store_name, "owner": batch.owner_name,
            "creator": batch.created_by_name, "createdAt": batch.created_at.isoformat(),
            "archived": batch.archived_at is not None, "version": batch.version,
            "total": sum(counts.values()), "closed": counts.get(True, 0)}


def order(query):
    return query.order_by(
        case(PRIORITIES, value=Item.priority, else_=1),
        case({u: i for i, u in enumerate(URGENCY_ORDER)}, value=Task.urgency, else_=len(URGENCY_ORDER)),
        Task.stockout_date.is_(None), Task.stockout_date, Task.due_at.is_(None), Task.due_at, Task.id,
    )


@router.get("")
def list_batches(archived: bool = False, page: int = Query(1, ge=1),
                 size: int = Query(20, ge=1, le=50),
                 user: User = Depends(permission), db: Session = Depends(get_db)):
    if not ready(db):
        return {"ready": False, "items": [], "total": 0}
    scope = resolve_scope(user, db)
    query = db.query(Batch).filter(Batch.archived_at.isnot(None) if archived else Batch.archived_at.is_(None))
    if not scope.admin:
        query = query.filter(Batch.created_by == scope.user_id)
    total = query.count()
    rows = query.order_by(Batch.id.desc()).offset((page-1)*size).limit(size).all()
    return {"ready": True, "items": [batch_out(db, scope, b) for b in rows], "total": total}


@router.post("/preview")
def preview(body: BatchRange, user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    scope = resolve_scope(user, db)
    rows = candidates(db, scope, body).order_by(Task.opened_at, Task.id).limit(501).all()
    if len(rows) > 500:
        raise HTTPException(422, "超过 500 条，请缩小日期范围或选择一个店铺")
    from restock_board.supply_router import _task_out
    from restock_board.supply_state import states_for
    states = states_for(db, rows)
    return {"items": [_task_out(t, scope, states[t.id]) for t in rows], "total": len(rows)}


@router.post("")
def create_batch(body: CreateBatch, user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    scope = resolve_scope(user, db)
    fingerprint = sha256(body.model_dump_json().encode()).hexdigest()

    def replay():
        existing = db.query(Batch).filter_by(request_key=str(body.requestKey)).first()
        if existing is None:
            return None
        if existing.created_by != user.id or existing.request_hash != fingerprint:
            raise HTTPException(409, "这次保存的内容已变化，请重新预览后创建")
        return {"batch": batch_out(db, scope, existing), "externalWrites": False}

    previous = replay()
    if previous:
        return previous
    expected = {i.taskId: i.version for i in body.items}
    rows = candidates(db, scope, body).filter(Task.id.in_(expected)).with_for_update().all()
    if len(rows) != len(expected) or any(t.version != expected[t.id] for t in rows):
        raise HTTPException(409, "部分任务已更新、关闭或超出权限，请重新预览再创建")
    now = now_cn()
    batch = Batch(name=body.name, start_date=body.startDate, end_date=body.endDate,
                  include_backlog=body.includeBacklog, store_name=body.store, owner_name=body.owner,
                  created_by=user.id, created_by_name=user.full_name or user.username,
                  request_key=str(body.requestKey), request_hash=fingerprint, created_at=now)
    try:
        db.add(batch)
        db.flush()
        for t in rows:
            db.add(Item(batch_id=batch.id, task_id=t.id, priority="正常", note="", updated_at=now))
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = replay()
        if previous:
            return previous
        raise
    return {"batch": batch_out(db, scope, batch), "externalWrites": False}


@router.patch("/{batch_id}/items/{task_id}")
def arrange(batch_id: int, task_id: int, body: Arrangement,
            user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    scope = resolve_scope(user, db)
    batch = get_batch(db, scope, batch_id, lock=True)
    if batch.archived_at:
        raise HTTPException(409, "批次已归档，请先恢复再调整安排")
    task = scope.query(db.query(Task)).filter(Task.id == task_id).with_for_update().first()
    if task is None or not scope.can_write(task):
        raise HTTPException(403, "当前无权调整这条任务的安排")
    item = db.query(Item).filter_by(batch_id=batch_id, task_id=task_id).with_for_update().first()
    if item is None:
        raise HTTPException(404, "这条任务不在该批次中")
    if item.version != body.version:
        raise HTTPException(409, "安排已被更新，请刷新后再修改")
    before = {"priority": item.priority, "note": item.note}
    if before != {"priority": body.priority, "note": body.note}:
        item.priority, item.note, item.updated_at = body.priority, body.note, now_cn()
        db.add(Event(task_id=task_id, event_type="批次安排", before_json={"batchId": batch_id, **before},
                     after_json={"batchId": batch_id, "priority": item.priority, "note": item.note},
                     actor=user.full_name or user.username, created_at=item.updated_at))
        try:
            db.commit()
        except StaleDataError as exc:
            db.rollback()
            raise HTTPException(409, "安排已被更新，请刷新后再修改") from exc
    return {"item": item_out(item, task, scope, batch), "externalWrites": False}


@router.patch("/{batch_id}")
def archive(batch_id: int, body: ArchiveInput,
            user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    scope = resolve_scope(user, db)
    if scope.readonly and not scope.admin:
        raise HTTPException(403, "当前账号仅可查看")
    batch = get_batch(db, scope, batch_id, lock=True)
    if batch.version != body.version:
        raise HTTPException(409, "批次已更新，请刷新后重试")
    if bool(batch.archived_at) != body.archived:
        batch.archived_at = now_cn() if body.archived else None
        try:
            db.commit()
        except StaleDataError as exc:
            db.rollback()
            raise HTTPException(409, "批次已更新，请刷新后重试") from exc
    return {"batch": batch_out(db, scope, batch), "externalWrites": False}


def csv_cell(value):
    value = str(value if value is not None else "")
    
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


@router.get("/{batch_id}/export")
def export_batch(batch_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    scope = resolve_scope(user, db)
    batch = get_batch(db, scope, batch_id)
    rows = order(scope.query(db.query(Task, Item)).join(Item, Item.task_id == Task.id)
                 .filter(Item.batch_id == batch_id)).all()
    from .supply_state import states_for
    states = states_for(db, [t for t, _ in rows], now_cn())
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["批次", "任务编号", "店铺", "ASIN", "Seller SKU", "本地SKU", "产品", "负责人",
                     "首次下发", "数据日期", "人工优先级", "本批备注", "系统急缓", "当前环节", "运营决定",
                     "决定原因", "复核日", "系统建议采购件数", "系统建议本地发件数",
                     "执行采购空派", "执行采购卡航", "执行采购海派", "执行本地空派", "执行本地卡航", "执行本地海派",
                     "采购进度", "发货进度", "用途"])
    for task, item in rows:
        decision, latest = task.decision_json or {}, task.latest_json or {}
        state = states[task.id]
        stage_label = state["status"]
        if stage_label == "系统判断不补" and not task.closed_at:
            stage_label = "建议0件复核逾期" if state["responsibility"] == "运营" else "建议0件待复核"
        manual = task.decision in ("改量", "确认") and not decision.get("reviewExpired")
        quantities = [(decision.get(group) or {}).get(lane, "") if manual else ""
                      for group in ("buy", "local") for lane in ("air", "kahang", "sea")]
        values = [batch.name, task.id, task.store_name, task.asin, task.seller_sku, task.local_sku,
                  task.product_name, task.owner_name, task.opened_at.isoformat(), latest.get("snapshot_date"),
                  item.priority, item.note, task.urgency, stage_label, task.decision,
                  decision.get("reason"), decision.get("reviewDate"), latest.get("buy_total"), latest.get("local_total"),
                  *quantities, states[task.id]["purchaseStage"], task.ship_stage, "核对清单；不是采购单或可直接导入的发货计划"]
        writer.writerow([csv_cell(v) for v in values])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="restock-batch-{batch_id}.csv"'})
