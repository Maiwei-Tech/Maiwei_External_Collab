"""Portal consolidation, immutable Excel and transactional quantity reservations."""
from collections import defaultdict
from datetime import date
import hashlib
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictBool
from sqlalchemy import inspect, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer
from auth.models import User
from database import get_db
from .supply_access import permission, resolve_scope
from .supply_tracking_models import RestockTrackTask
from .supply_ticket_models import SupplyTicket
from .supply_ticket_plan import plan
from .supply_ticket_workbook import render
from .supply_jobs import now_cn
from .supply_ticket_materials import load_materials, freeze_material

router = APIRouter(prefix="/shipments/compose", tags=["门户凑票"])


def ready(db):
    if not inspect(db.connection()).has_table(SupplyTicket.__tablename__):
        raise HTTPException(503, "门户凑票表未就绪，请完成部署迁移144")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def batch_context(db, user, batch_id, lock=False):
    if batch_id is None:
        return None, {}
    from .supply_batches import get_batch, require_ready
    from .supply_batch_models import RestockTrackBatchItem
    require_ready(db)
    batch = get_batch(db, resolve_scope(user, db), batch_id, lock=lock)
    if batch.archived_at:
        raise HTTPException(409, "该批次已归档，请恢复后再凑票")
    members = db.query(RestockTrackBatchItem).filter_by(batch_id=batch.id).populate_existing().all()
    return batch, {m.task_id: dict(priority=m.priority, note=m.note, version=m.version) for m in members}


def candidates_for(db, user):
    scope = resolve_scope(user, db)
    tasks = scope.query(db.query(RestockTrackTask)).filter(
        RestockTrackTask.closed_at.is_(None), RestockTrackTask.decision.in_(["确认", "改量"])).all()
    return [t for t in tasks if scope.can_write(t) and not (t.decision_json or {}).get("reviewExpired")
            and sum(((t.decision_json or {}).get("local") or {}).values()) > 0]


@router.get("/candidates")
def candidates(batch_id: int | None = Query(default=None, gt=0),
               user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    batch, members = batch_context(db, user, batch_id)
    tasks = candidates_for(db, user)
    availability = {}
    if batch:
        from .supply_batches import PRIORITIES
        tasks = [t for t in tasks if t.id in members]
        tasks.sort(key=lambda t: (PRIORITIES[members[t.id]["priority"]], t.id))
    allocations, holds = reservations(db, {t.local_sku.casefold() for t in tasks if t.local_sku})
    current = current_supply(db, user, tasks)
    for t in tasks:
        local, free, _, reason = available_supply(t, current, allocations, holds)
        availability[t.id] = dict(local=local, availableQuantity=free, blockedReason=reason)
    materials = load_materials(tasks)
    return {"items": [{**dict(taskId=t.id, version=t.version, store=t.store_name, sku=t.local_sku,
        name=t.product_name, owner=t.owner_name, local=t.decision_json["local"], **materials[t.id]),
        **availability.get(t.id, {}), "arrangement": members.get(t.id)} for t in tasks]}


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    taskId: StrictInt = Field(gt=0)
    version: StrictInt = Field(gt=0)
    englishName: str = Field(min_length=1, max_length=200)
    weightG: float = Field(gt=0, le=1000000, allow_inf_nan=False)
    materialsVersion: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Choice] = Field(min_length=1, max_length=50)
    planDate: date
    materialsChecked: StrictBool
    batchId: StrictInt | None = Field(default=None, gt=0)


class Create(Preview):
    requestId: UUID
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


def source_rows(db, user, tasks):
    """Reuse actual stock/received-supply and pending-plan checks, not old XLSX outputs."""
    from new_product_shipping.restock_service import load_restock_candidates
    from new_product_shipping.signed_evidence import load_signed_orders
    from .supply_shipping import business
    destinations = {t.sid: dict(sid=t.sid, name=t.store_name, operator=t.owner_name) for t in tasks}
    targets = [dict(sid=t.sid, asin=t.asin, seller_sku=t.seller_sku, local_sku=t.local_sku) for t in tasks]
    with business() as conn:
        return load_restock_candidates(conn, destinations, targets,
            lambda orders: load_signed_orders(conn, db, user.id, orders), planning_mode="manual")


def current_supply(db, user, tasks):
    
    
    groups = []
    for task in tasks:
        if not task.local_sku:
            continue
        group = next((g for g in groups if g[0].owner_name == task.owner_name
                      and all(t.local_sku.casefold() != task.local_sku.casefold() for t in g)), None)
        if group is None:
            groups.append([task])
        else:
            group.append(task)
    return [row for group in groups for row in source_rows(db, user, group)]


def reservations(db, selected_skus):
    allocations, inventory_holds = defaultdict(int), defaultdict(int)
    if not selected_skus:
        return allocations, inventory_holds
    active = [row for row in db.query(SupplyTicket).options(defer(SupplyTicket.file_data)).filter(SupplyTicket.status != "CANCELLED")
              if any(line["sku"].casefold() in selected_skus for line in row.payload["lines"])]
    
    
    
    from .supply_portal_shipping import covered_by_business
    covered = covered_by_business(active, db=db)
    for ticket in active:
        for line in ticket.payload["lines"]:
            allocations[(line["taskId"], line["sourceLane"])] += line["qty"]
            if ticket.id not in covered:
                inventory_holds[line["sku"].casefold()] += line["qty"]
    return allocations, inventory_holds


def available_supply(t, current, allocations, holds):
    local = {lane: max(0, qty - allocations[(t.id, lane)]) for lane, qty in t.decision_json["local"].items()}
    supply = [r for r in current if str(r["sid"]) == t.sid and r["sku"] == t.local_sku
              and r["msku"] == t.seller_sku and r["asin"] == t.asin and r["status"] == "可发货"]
    reason, item, free = "", None, 0
    if not t.local_sku or t.store_name.rsplit("-", 1)[-1] not in ("UK", "DE", "AU"):
        reason = "缺少SKU或店铺国家暂不支持"
    elif not sum(local.values()):
        reason = "已确认数量已全部安排到发货票"
    elif len(supply) != 1:
        reason = "库存不可用或涉及多个出货仓，请先核实仓库"
    else:
        item = supply[0]
        free = max(0, (item.get("max_quantity") or 0) - holds[t.local_sku.casefold()])
        if sum(local.values()) > free:
            reason = f"剩余确认量超过当前可发余额{free}件，请核对库存、已有票或修改决定"
    return local, free, item, reason


def build(db, user, body):
    ready(db)
    if not body.materialsChecked:
        raise HTTPException(422, "请核实英文报关品名和单件凑票重量后再凑票")
    if body.planDate < now_cn().date():
        raise HTTPException(422, "计划发货日期不能早于今天")
    choices = {c.taskId: c for c in body.items}
    if len(choices) != len(body.items):
        raise HTTPException(422, "不能重复选择任务")
    
    
    batch, members = batch_context(db, user, body.batchId, lock=True)
    if batch and not choices.keys() <= members.keys():
        raise HTTPException(409, "所选任务不属于本批次，请重新选择")
    visible = {t.id: t for t in candidates_for(db, user)}
    if not choices.keys() <= visible.keys():
        raise HTTPException(409, "任务未确认、已关闭或不在本人可办理范围，请刷新")
    tasks = [visible[key] for key in choices]
    
    
    skus = sorted({t.local_sku for t in tasks if t.local_sku})
    db.query(RestockTrackTask).filter(func.lower(RestockTrackTask.local_sku).in_([s.lower() for s in skus])).order_by(
        RestockTrackTask.id).with_for_update().populate_existing().all()
    by_sku = defaultdict(list)
    for t in tasks:
        if t.version != choices[t.id].version or t.decision not in ("确认", "改量") or t.closed_at:
            raise HTTPException(409, "任务版本已变化，请重新选择")
        if not t.local_sku or t.store_name.rsplit("-", 1)[-1] not in ("UK", "DE", "AU"):
            raise HTTPException(409, "缺少SKU或店铺国家暂不支持")
        by_sku[t.local_sku.casefold()].append(t)
    if any(len(group) > 1 for group in by_sku.values()):
        raise HTTPException(409, "同SKU多商品或跨店共享库存，请一次只选其中一个商品")
    from .supply_decisions import read_current_snapshot
    from .supply_portal_shipping import local_plan_context
    contexts = local_plan_context(db, tasks)
    snapshots = {}
    for task in tasks:
        snapshots[task.id] = read_current_snapshot(task, now_cn().date(), allow_existing_execution=True,
                                                  allowed_shipping_instances=contexts[task.id]["instances"])
        info = task.decision_json or {}
        source = (task.latest_json or {}).get("quantity_evidence", {}).get("source", {})
        if (info.get("reviewExpired") or str(info.get("snapshotId")) != str(source.get("snapshotId"))
                or info.get("generatedAt") != str(snapshots[task.id].get("generated_at"))
                or info.get("snapshotDate") != str(snapshots[task.id].get("snapshot_date"))):
            raise HTTPException(409, "运营决定对应的建议已变化，请重新确认")
    allocations, inventory_holds = reservations(db, {s.casefold() for s in skus})
    current = current_supply(db, user, tasks)
    materials = load_materials(tasks, snapshots)
    rows = []
    for t in tasks:
        local, free, item, reason = available_supply(t, current, allocations, inventory_holds)
        if not sum(local.values()):
            continue
        if reason:
            raise HTTPException(409, f"{t.local_sku}：{reason}")
        choice = choices[t.id]
        from .supply_quantity_evidence import number
        snapshot = snapshots[t.id]
        velocity = number(snapshot.get("daily_sales"))
        available = number(snapshot.get("fba_available"))
        days = available / velocity if velocity is not None and velocity > 0 and available is not None else None
        rows.append(dict(taskId=t.id, taskVersion=t.version, sid=t.sid, store=t.store_name,
            sku=t.local_sku, msku=t.seller_sku, asin=t.asin, name=t.product_name,
            fnsku=item["fnsku"], wid=item["wid"], warehouse=item["warehouse"], local=local,
            englishName=choice.englishName, weightG=choice.weightG,
            materialEvidence=freeze_material(choice, materials[t.id]),
            urgent=t.urgency in ("已断货", "紧急"), stockDays=days,
            arrangement=members.get(t.id)))
    try:
        result = plan(rows)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if batch:
        context = dict(id=batch.id, name=batch.name, version=batch.version,
                       items={str(key): members[key] for key in sorted(choices)})
        result["batch"] = context
        for ticket in result["tickets"]:
            ticket["batch"] = dict(id=batch.id, name=batch.name)
    result["planDate"] = body.planDate.isoformat()
    result["fingerprint"] = digest(result)
    return result


@router.post("/preview")
def preview(body: Preview, user: User = Depends(permission), db: Session = Depends(get_db)):
    result = build(db, user, body)
    db.rollback()  
    return result


@router.post("/create")
def create(body: Create, user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    prefix = str(body.requestId)
    request_hash = digest(body.model_dump())
    def replay():
        old = db.query(SupplyTicket).filter(SupplyTicket.request_key.like(prefix + ":%")).all()
        if old and any(t.owner_id != user.id or t.request_hash != request_hash for t in old):
            raise HTTPException(409, "请求号已用于其他出票内容")
        return {"ticketIds": [-t.id for t in old]} if old else None
    previous = replay()
    if previous:
        return previous
    result = build(db, user, body)
    previous = replay()  
    if previous:
        return previous
    if result["fingerprint"] != body.fingerprint:
        raise HTTPException(409, "批次安排、库存、占用或凑票结果已变化，请重新预览")
    if not result["tickets"]:
        raise HTTPException(409, "本次尚未凑够出票条件，请查看待凑原因")
    ids = []
    try:
        for index, ticket in enumerate(result["tickets"]):
            row = SupplyTicket(request_key=f"{prefix}:{index}", request_hash=request_hash,
                owner_id=user.id, sid=ticket["sid"], store=ticket["store"], plan_date=body.planDate,
                status="EXPORTED", payload=ticket, file_data=b"", file_hash="", created_at=now_cn())
            db.add(row)
            db.flush()
            code = f"PH-{row.id:08d}"
            row.file_data = render(ticket, code, body.planDate, user.full_name or user.username)
            row.file_hash = hashlib.sha256(row.file_data).hexdigest()
            ids.append(-row.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        previous = replay()
        if previous:
            return previous
        raise HTTPException(409, "出票发生并发变化，请刷新核对") from exc
    return {"ticketIds": ids, "waiting": result["waiting"]}


@router.post("/{ticket_id}/cancel")
def cancel(ticket_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    row = db.query(SupplyTicket).filter_by(id=-ticket_id).with_for_update().first()
    scope = resolve_scope(user, db)
    if not row or (not scope.admin and (scope.readonly or row.sid not in scope.writable_sids)):
        raise HTTPException(404, "发货票不存在或不可办理")
    from .supply_dispatch_models import RestockDispatch
    action = db.get(RestockDispatch, ticket_id)
    from .supply_shipping_models import RestockTrackShipment
    binding = db.get(RestockTrackShipment, ticket_id)
    if row.instance_code or (binding and binding.instance_code) or (action and action.status != "prepared"):
        raise HTTPException(409, "已经尝试提交审批，不能取消票或释放数量，请先核实原审批")
    row.status = "CANCELLED"
    row.payload = {**row.payload, "cancelledBy": user.id, "cancelledAt": now_cn().isoformat()}
    db.commit()
    return {"cancelled": True}
