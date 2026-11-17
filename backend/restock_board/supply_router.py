"""See the collaboration README for environment and data scope."""
from collections import Counter
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from sqlalchemy import case, inspect, or_, tuple_
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from restock_board.supply_access import permission, resolve_scope, pilot_sids
from restock_board.supply_decisions import (DecisionInput, BatchDecision, LocalDecisionInput,
    blocked_reason, save_decision, save_local_decision, can_review_local)
from auth.models import User
from database import get_db
from restock_board.supply_tracking import URGENCY_ORDER
from restock_board.supply_state import states_for, task_work_view
from restock_board.supply_evidence import offer_key
from restock_board.supply_quantity_evidence import task_quantity_evidence
from restock_board.supply_tracking_models import (
    RestockTrackEvent, RestockTrackLink, RestockTrackRun, RestockTrackTask,
)

router = APIRouter(prefix="/api/puhuo-supply", tags=["备货执行跟踪"])
OVERDUE_RESPONSIBILITY = ("运营", "采购", "审批")
NOT_READY = "数据表尚未建立：随发版的部署迁移建表，建好后由定时任务或「手动触发」生成数据。"
LATEST_FIELDS = ("buy", "local", "buy_total", "local_total", "fba_available", "sales_14d", "transit", "buying",
                 "purchasing_signed", "transit_unknown", "restock_method", "bridge_state", "stockout_date", "earliest_supply",
                 "gap_days", "grade", "head_status", "snapshot_date")
_ready_cache = {"ok": False}


class TaskLookupItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sid: StrictStr = Field(min_length=1, max_length=32)
    asin: StrictStr = Field(min_length=1, max_length=32)
    sellerSku: StrictStr = Field(min_length=1, max_length=128)


class TaskLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[TaskLookupItem] = Field(min_length=1, max_length=100)


def _ready(db):
    if not _ready_cache["ok"]:
        _ready_cache["ok"] = inspect(db.get_bind()).has_table(RestockTrackTask.__tablename__)
    return _ready_cache["ok"]


def _iso(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def _task_out(t, scope, state=None):
    latest = t.latest_json or {}
    info = dict(t.decision_json or {})
    if state is not None:
        info["actionDueAt"] = state["dueAt"]
    return {
        "version": t.version, "decision": t.decision, "decisionInfo": info,
        "canDecide": blocked_reason(t, scope) is None, "decisionBlockedReason": blocked_reason(t, scope),
        "canManagePurchase": scope.can_write(t),
        "canReviewLocal": bool(can_review_local(t, scope)),
        "blockers": state["blockers"] if state else [],
        "id": t.id, "sid": t.sid, "store": t.store_name, "asin": t.asin, "sellerSku": t.seller_sku,
        "localSku": t.local_sku, "productName": t.product_name, "owner": t.owner_name,
        "ownerUserId": t.owner_user_id, "openedAt": _iso(t.opened_at), "dueAt": _iso(t.due_at),
        "initial": t.initial_stock, "category": t.category, "openReason": t.open_reason,
        "urgency": t.urgency, "alertKinds": t.alert_kinds or [], "stockoutDate": _iso(t.stockout_date),
        "chainDeadline": _iso(t.chain_deadline), "chainChannel": t.chain_channel, "chainKind": t.chain_kind,
        "status": state["status"] if state else t.status,
        "responsibility": state["responsibility"] if state else t.responsibility,
        "overdue": state["overdue"] if state else t.responsibility in OVERDUE_RESPONSIBILITY,
        "purchaseStage": state["purchaseStage"] if state else t.purchase_stage,
        "purchaseDueAt": state["purchaseDueAt"] if state else _iso(t.purchase_due_at),
        "purchaseLate": bool((t.purchase_json or {}).get("late")),
        "shipStage": t.ship_stage, "shipDueAt": _iso(t.ship_due_at), "shipLate": bool((t.ship_json or {}).get("late")),
        "latest": {k: latest.get(k) for k in LATEST_FIELDS},
        "closedAt": _iso(t.closed_at), "closeReason": t.close_reason,
    }


def _run_out(run):
    if run is None:
        return None
    return {"id": run.id, "runDate": _iso(run.run_date), "trigger": run.trigger, "status": run.status,
            "snapshotDate": _iso(run.snapshot_date), "snapshotGeneratedAt": _iso(run.snapshot_generated_at),
            "startedAt": _iso(run.started_at), "finishedAt": _iso(run.finished_at),
            "error": run.error, "summary": run.summary or {}}


@router.get("/summary")
def summary(_: User = Depends(permission), db: Session = Depends(get_db), store: str = "", owner: str = ""):
    """页头和顶部卡片：最近一次运行、数据源到没到、各状态计数、筛选项。"""
    if not _ready(db):
        return {"ready": False, "message": NOT_READY}
    scope = resolve_scope(_, db)
    latest = db.query(RestockTrackRun).order_by(RestockTrackRun.started_at.desc(), RestockTrackRun.id.desc()).first()
    last_ok = (db.query(RestockTrackRun).filter_by(status="success")
               .order_by(RestockTrackRun.started_at.desc(), RestockTrackRun.id.desc()).first())
    open_q = scope.query(db.query(RestockTrackTask)).filter(RestockTrackTask.closed_at.is_(None))
    filtered_q = open_q
    if store:
        filtered_q = filtered_q.filter(RestockTrackTask.store_name == store)
    if owner:
        filtered_q = filtered_q.filter(RestockTrackTask.owner_name == owner)
    tasks = filtered_q.all()
    states = states_for(db, tasks)
    by_status = Counter(v["status"] for v in states.values())
    by_resp = Counter(v["responsibility"] for v in states.values())
    due_today = sum(any(b["key"] == "due_today" for b in v["blockers"]) for v in states.values())
    stores = [s for (s,) in open_q.with_entities(RestockTrackTask.store_name).distinct().order_by(RestockTrackTask.store_name)]
    owners = [o for (o,) in open_q.with_entities(RestockTrackTask.owner_name).distinct().order_by(RestockTrackTask.owner_name) if o]
    return {
        "ready": True, "latestRun": _scoped_run(latest, scope), "lastSuccess": _scoped_run(last_ok, scope),
        "access": {"admin": scope.admin, "pilotEnabled": bool(pilot_sids())},
        "open": sum(by_status.values()), "byStatus": by_status, "byResponsibility": by_resp,
        "dueToday": due_today, "overdue": sum(by_resp.get(r, 0) for r in OVERDUE_RESPONSIBILITY),
        "filters": {"stores": stores, "owners": owners}, "scope": {"store": store, "owner": owner},
    }


@router.get("/tasks")
def list_tasks(
    status: str = "", responsibility: str = "", category: str = "", urgency: str = "",
    store: str = "", owner: str = "", overdue: bool = False, q: str = Query("", max_length=100),
    closed: bool = False, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    _: User = Depends(permission), db: Session = Depends(get_db),
    task_id: Annotated[int | None, Query(ge=1)] = None,
    batch_id: Annotated[int | None, Query(ge=1)] = None,
    work_view: Literal["", "action", "arrival"] = "",
):
    """任务列表：默认只看未关闭的，按急缓 → 预计断货日 → 期限排。"""
    if not _ready(db):
        return {"ready": False, "message": NOT_READY, "items": [], "total": 0, "page": page, "size": size}
    scope = resolve_scope(_, db)
    query = scope.query(db.query(RestockTrackTask)).filter(
        RestockTrackTask.closed_at.isnot(None) if closed else RestockTrackTask.closed_at.is_(None))
    batch = None
    if batch_id is not None:
        from restock_board import supply_batches as batches
        from restock_board.supply_batch_models import RestockTrackBatchItem as BatchItem
        batches.require_ready(db)
        batch = batches.get_batch(db, scope, batch_id)
        query = query.join(BatchItem, BatchItem.task_id == RestockTrackTask.id).filter(BatchItem.batch_id == batch_id)
    if task_id is not None:
        query = query.filter(RestockTrackTask.id == task_id)
    for column, value in ((RestockTrackTask.category, category), (RestockTrackTask.urgency, urgency),
                          (RestockTrackTask.store_name, store), (RestockTrackTask.owner_name, owner)):
        if value:
            query = query.filter(column == value)
    keyword = q.strip()
    if keyword:
        like = f"%{keyword}%"
        query = query.filter(or_(RestockTrackTask.asin.ilike(like), RestockTrackTask.seller_sku.ilike(like),
                                 RestockTrackTask.local_sku.ilike(like), RestockTrackTask.product_name.ilike(like)))
    rank = case({u: i for i, u in enumerate(URGENCY_ORDER)}, value=RestockTrackTask.urgency, else_=len(URGENCY_ORDER))
    ordered = (batches.order(query) if batch else query.order_by(
        case((or_(RestockTrackTask.category == "系统问题", RestockTrackTask.owner_user_id.is_(None)), 1), else_=0),
        rank, RestockTrackTask.stockout_date.is_(None), RestockTrackTask.stockout_date,
        RestockTrackTask.due_at.is_(None), RestockTrackTask.due_at, RestockTrackTask.id))
    rows = ordered.all()
    states = states_for(db, rows)
    rows = [t for t in rows if (not status or states[t.id]["status"] == status)
            and (not responsibility or states[t.id]["responsibility"] == responsibility)
            and (not work_view or task_work_view(t, states[t.id]) == work_view)
            and (not overdue or states[t.id]["overdue"])]
    total = len(rows)
    rows = rows[(page - 1) * size:page * size]
    items = [_task_out(t, scope, states[t.id]) for t in rows]
    if batch:
        arrangements = {i.task_id: i for i in db.query(BatchItem).filter(
            BatchItem.batch_id == batch_id, BatchItem.task_id.in_([t.id for t in rows])).all()}
        for task, out in zip(rows, items):
            out["arrangement"] = batches.item_out(arrangements[task.id], task, scope, batch)
    return {"ready": True, "items": items, "total": total, "page": page, "size": size}


@router.post("/tasks/lookup")
def lookup_tasks(body: TaskLookupInput, _: User = Depends(permission), db: Session = Depends(get_db)):
    """只读映射已授权的未关闭任务；身份按取数时的 offer_key 精确匹配。"""
    if not _ready(db):
        return {"ready": False, "items": []}
    scope = resolve_scope(_, db)
    keys = {offer_key(item.sid, item.asin, item.sellerSku) for item in body.items}
    
    
    pairs = sorted({(sid, asin) for sid, asin, _sku in keys})
    rows = (scope.query(db.query(RestockTrackTask))
            .filter(RestockTrackTask.closed_at.is_(None),
                    tuple_(RestockTrackTask.sid, RestockTrackTask.asin).in_(pairs))
            .order_by(RestockTrackTask.id).all())
    states = states_for(db, rows)
    found = {}
    for row in rows:
        key = offer_key(row.sid, row.asin, row.seller_sku)
        if key not in keys:
            continue
        if key in found:
            raise HTTPException(409, "同一商品身份匹配到多条备货任务，请先核对数据")
        found[key] = row
    
    requested = {(item.sid, item.asin, item.sellerSku): item for item in body.items}
    items = []
    for item in requested.values():
        row = found.get(offer_key(item.sid, item.asin, item.sellerSku))
        if row is not None:
            items.append({"sid": item.sid, "asin": item.asin, "sellerSku": item.sellerSku,
                          "taskId": row.id, "status": states[row.id]["status"]})
    return {"ready": True, "items": items}


@router.get("/tasks/{task_id}")
def task_detail(task_id: int, _: User = Depends(permission), db: Session = Depends(get_db)):
    """任务详情：首次下发的建议对比最新、采购和发货两部分进度、关联单据、事件时间线。"""
    if not _ready(db):
        raise HTTPException(503, NOT_READY)
    scope = resolve_scope(_, db)
    task = scope.query(db.query(RestockTrackTask)).filter(RestockTrackTask.id == task_id).first()
    if task is None:
        raise HTTPException(404, "补货任务不存在")
    links = db.query(RestockTrackLink).filter_by(task_id=task_id).order_by(RestockTrackLink.created_at).all()
    events = (db.query(RestockTrackEvent).filter_by(task_id=task_id)
              .order_by(RestockTrackEvent.created_at.desc(), RestockTrackEvent.id.desc()).limit(100).all())
    return {
        **_task_out(task, scope, states_for(db, [task])[task.id]),
        "first": task.system_json or {}, "latestFull": task.latest_json or {},
        "quantityEvidence": task_quantity_evidence(task.latest_json or {}),
        "purchase": task.purchase_json or {}, "ship": task.ship_json or {},
        "links": [{"type": l.doc_type, "key": l.doc_key, "qty": l.qty, "match": l.match_method,
                   "detail": l.detail or {}, "updatedAt": _iso(l.updated_at)} for l in links],
        "events": [{"type": e.event_type, "before": e.before_json, "after": e.after_json, "actor": e.actor,
                    "at": _iso(e.created_at)} for e in events],
    }


def _scoped_run(run, scope):
    data = _run_out(run)
    if data is None or scope.admin:
        return data
    
    return {k: data[k] for k in ("id", "runDate", "status", "snapshotDate", "snapshotGeneratedAt", "startedAt", "finishedAt")}


@router.post("/tasks/{task_id}/decision")
def decide(task_id: int, body: DecisionInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    if not _ready(db):
        raise HTTPException(503, NOT_READY)
    scope = resolve_scope(user, db)
    try:
        task = save_decision(db, task_id, body, user, scope)
        return {"task": _task_out(task, scope, states_for(db, [task])[task.id]), "externalWrites": False}
    except Exception:
        db.rollback()
        raise


@router.post("/tasks/{task_id}/local-decision")
def decide_local(task_id: int, body: LocalDecisionInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    if not _ready(db):
        raise HTTPException(503, NOT_READY)
    scope = resolve_scope(user, db)
    try:
        task = save_local_decision(db, task_id, body, user, scope)
        return {"task": _task_out(task, scope, states_for(db, [task])[task.id]), "externalWrites": False}
    except Exception:
        db.rollback()
        raise


@router.post("/decisions/batch")
def decide_batch(body: BatchDecision, user: User = Depends(permission), db: Session = Depends(get_db)):
    if not _ready(db):
        raise HTTPException(503, NOT_READY)
    scope = resolve_scope(user, db)
    results = []
    for item in body.items:
        try:
            task = save_decision(db, item.taskId, DecisionInput(version=item.version, action=body.action,
                reason=body.reason, reviewDate=body.reviewDate), user, scope)
            results.append({"taskId": item.taskId, "ok": True, "task": _task_out(task, scope, states_for(db, [task])[task.id])})
        except HTTPException as exc:
            db.rollback()
            results.append({"taskId": item.taskId, "ok": False, "status": exc.status_code, "detail": exc.detail})
        except SQLAlchemyError:
            db.rollback()
            results.append({"taskId": item.taskId, "ok": False, "status": 503, "detail": "保存失败，请刷新任务核对结果后重试"})
        except Exception:
            db.rollback()
            raise
    return {"results": results, "externalWrites": False}


from restock_board.supply_batches import router as batch_router
router.include_router(batch_router)
from restock_board.supply_purchase import router as purchase_router
router.include_router(purchase_router)
from restock_board.supply_tickets import router as compose_router
router.include_router(compose_router)
from restock_board.supply_shipping import router as shipping_router
router.include_router(shipping_router)
from restock_board.supply_dispatch import router as dispatch_router
router.include_router(dispatch_router)
from restock_board.supply_reports import router as report_router
router.include_router(report_router)
from restock_board.supply_reminders import router as reminder_router
router.include_router(reminder_router)
