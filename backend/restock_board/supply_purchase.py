"""Task-scoped purchase plans. Reuse the existing durable ERP action executor."""
from datetime import date, timedelta
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from .supply_access import permission, resolve_scope
from .supply_tracking_models import RestockTrackTask, RestockTrackLink, RestockTrackEvent
from .purchase_action_models import PurchaseAction
from . import purchase_actions as actions
from .supply_tracking import PURCHASE_SYNC_STAGE

router = APIRouter(prefix="/tasks/{task_id}/purchase", tags=["备货任务采购"])
LINK = "purchase_action"


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt = Field(ge=1)
    wid: StrictInt = Field(gt=0)
    expect_date: date | None = None
    remark: str = Field(default="", max_length=400)


def task_for(db, user, task_id):
    scope = resolve_scope(user, db)
    task = scope.query(db.query(RestockTrackTask)).filter_by(id=task_id).with_for_update().first()
    if task is None:
        raise HTTPException(404, "补货任务不存在或不在授权范围")
    if not scope.can_write(task):
        raise HTTPException(403, "仅负责人或管理员可办理采购")
    return task


def quantity(task):
    from .supply_decisions import Quantities
    from pydantic import ValidationError
    info = task.decision_json or {}
    if task.purchase_stage:
        raise HTTPException(409, "当前任务已有采购进度，请查看原采购记录，不能重复创建采购计划")
    if task.closed_at or task.decision not in ("确认", "改量") or info.get("reviewExpired"):
        raise HTTPException(409, "请先核对最新建议并记录确认或改量决定")
    try:
        qty = sum(Quantities.model_validate(info.get("buy")).model_dump().values())
    except ValidationError as exc:
        raise HTTPException(409, "已记录的新采购数量不完整，请重新核对") from exc
    if not 0 < qty <= 1000000:
        raise HTTPException(409, "没有可创建采购计划的新采购数量；本地仓发不计入采购量")
    return qty


def latest_action(db, task):
    link = db.query(RestockTrackLink).filter_by(task_id=task.id, doc_type=LINK).order_by(
        RestockTrackLink.id.desc()).first()
    if not link:
        return None
    action = db.get(PurchaseAction, link.doc_key)
    if action is None:
        raise HTTPException(409, "关联采购操作记录缺失，请核对原记录")
    return action


def identity(task):
    from .purchase_action_router import Identity
    return Identity(sid=task.sid, asin=task.asin, seller_sku=task.seller_sku)


def check_current(db, user, task, exclude=None):
    from . import purchase_action_router as api
    from .supply_decisions import read_current_snapshot
    row = read_current_snapshot(task, actions.now().date())
    if row["id"] != (task.decision_json or {}).get("snapshotId"):
        raise HTTPException(409, "建议快照已变化，请重新记录决定后再采购")
    result = api.plan_check(api.PlanCheck(targets=[api.PlanCheckTarget(
        **identity(task).model_dump(), plan_sid=task.sid,
        snapshot_id=row["id"], snapshot_scope="puhuo", exclude_action_id=exclude)]), user, db)
    if len(result["rows"]) != 1 or result["rows"][0]["status"] != "clear":
        raise HTTPException(409, "该商品已有采购或采购结果待核，请先查看原采购进度，未创建新计划")


@router.get("")
def read(task_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    from .supply_state import states_for
    task = task_for(db, user, task_id)
    action = latest_action(db, task)
    state = states_for(db, [task])[task.id]
    evidence = task.purchase_json or {}
    return {"action": actions.serialize(action) if action else None,
            "purchase": {"stage": state["purchaseStage"], "plans": evidence.get("plans") or [],
                         "orders": evidence.get("orders") or [], "updatedAt": task.updated_at}}


@router.get("/options")
def options(task_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_action_router as api
    task = task_for(db, user, task_id)
    qty = quantity(task)
    data = api.plan_options(identity(task), user, db)
    if data["sku"] != task.local_sku:
        raise HTTPException(409, "商品SKU映射已变化，请重新核对")
    return {"quantity": qty, "store": task.store_name, "sku": task.local_sku,
            "warehouses": data["warehouses"], "default_wid": data["default_wid"]}


@router.post("/preview")
def preview(task_id: int, body: PreviewInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_action_router as api
    task = task_for(db, user, task_id)
    if task.version != body.version:
        raise HTTPException(409, "任务已更新，请关闭窗口并刷新后重试")
    old = latest_action(db, task)
    if old and old.status in ("running", "unknown", "success"):
        return actions.serialize(old)
    qty = quantity(task)
    at = actions.now()
    if body.expect_date and body.expect_date < at.date():
        raise HTTPException(422, "期望到货日期不能早于今天")
    check_current(db, user, task)
    with api._get_engine().connect() as conn:
        offer = api.resolve(conn, db, user, identity(task))
        if offer["local_sku"] != task.local_sku:
            raise HTTPException(409, "商品SKU映射已变化，请重新核对")
    warehouse = next((w for w in api.warehouses() if w["wid"] == body.wid), None)
    if warehouse is None:
        raise HTTPException(422, "请选择有效本地仓")
    action_id = str(uuid.uuid4())
    request = actions.create_plan_body(offer, qty, body.wid, body.expect_date,
        actions.portal_plan_remark(f"备货任务#{task.id} [操作:{action_id}] {body.remark}".strip(), user))
    actions.guard(db)
    if old and old.status == "prepared":
        old.status = "superseded"
        old.updated_at = at
    action = PurchaseAction(id=action_id, owner_id=user.id, kind="plan",
        fingerprint=actions.digest([task.id, task.version, request]), identity=api.identity_of(offer),
        payload={"request": request, "warehouse": warehouse, "shop": task.store_name,
                 "restockTaskId": task.id, "taskVersion": task.version},
        status="prepared", result={}, created_at=at, updated_at=at)
    db.add(action)
    db.add(RestockTrackLink(task_id=task.id, doc_type=LINK, doc_key=action.id, qty=qty,
        match_method="任务创建", detail={}, confirmed_by=user.id, created_at=at, updated_at=at))
    db.commit()
    return actions.serialize(action)


class RecoverInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    planSn: str = Field(default="", max_length=80, pattern=r"^(PP[A-Za-z0-9-]+)?$")


def _plan_status(value):
    """Plan states are signed codes, not nonnegative quantities."""
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
        return parsed if float(value) == parsed else None
    except (TypeError, ValueError, OverflowError):
        return None


@router.post("/{action_id}/verify")
def verify(task_id: int, action_id: str, body: RecoverInput,
           user: User = Depends(permission), db: Session = Depends(get_db)):
    """Read ERP only; an absent/ambiguous match never permits another submission."""
    from . import purchase_action_router as api
    from .purchase_plan_check import live_pages, PLAN_PATH, CHECK_SECONDS, integer, stamp
    task = task_for(db, user, task_id)
    action = latest_action(db, task)
    if not action or action.id != action_id or action.payload.get("restockTaskId") != task.id:
        raise HTTPException(404, "该采购操作不属于当前任务或已被替换")
    if action.status not in ("unknown", "running"):
        return actions.serialize(action)
    at = actions.now()
    if action.status == "running" and at - action.updated_at < timedelta(minutes=2):
        raise HTTPException(409, "采购请求仍在处理中，请两分钟后核实结果；不要再次提交")
    request = action.payload["request"]
    item = request["data"][0]
    marker = f"[操作:{action.id}]"
    unique_marker = marker in request["remark"]
    if not unique_marker and not body.planSn:
        raise HTTPException(422, "这笔旧操作未保存唯一标记，请先到领星查到采购计划号，填写后核实关联；不会重新建单")
    
    db.commit()
    plans = live_pages(api.post_lingxing, PLAN_PATH, {
        "start_date": action.created_at.date().isoformat(), "end_date": at.date().isoformat(),
        "search_field_time": "creator_time", "sids": [int(item["sid"])]}, time.monotonic() + CHECK_SECONDS)
    matched = []
    for plan in plans:
        created = stamp(plan.get("create_time"))
        note = str(plan.get("plan_remark") or "") + " " + str(plan.get("remark") or "")
        if (body.planSn and plan["plan_sn"] != body.planSn):
            continue
        if (str(plan.get("sid")) != str(item["sid"]) or plan.get("sku") != item["sku"]
                or integer(plan.get("quantity_plan")) != item["quantity_plan"]
                or integer(plan.get("wid")) != item.get("wid")
                or created is None or not action.created_at - timedelta(seconds=60) <= created <= action.created_at + timedelta(minutes=31)
                or (marker not in note if unique_marker else f"备货任务#{task.id} " not in note)):
            continue
        matched.append(plan)
    task = task_for(db, user, task_id)
    actions.guard(db)
    db.refresh(action)
    if action.status not in ("unknown", "running"):
        return actions.serialize(action)
    action.updated_at = at
    if len(matched) != 1:
        action.status = "unknown"
        action.result = {**action.result, "verifiedAt": at.isoformat(),
            "note": "尚未找到唯一且完整匹配的领星采购计划，结果仍待核实。请核对领星计划号后再查，不要重复创建。"}
        db.commit()
        return actions.serialize(action)
    plan = matched[0]
    status = _plan_status(plan.get("status"))
    
    
    
    if status not in (2, -2):
        action.status = "unknown"
        action.result = {**action.result, "verifiedAt": at.isoformat(), "verifiedBy": user.id,
            "matched_plan_sn": plan["plan_sn"], "plan_status": status,
            "note": ("原采购计划已作废或处于无效状态，不能恢复为待下单。请核对原单及补货需求，不要重复创建。"
                     if status in (-3, 122, 124) else
                     "已找到原采购计划，但领星状态尚不能确认，未恢复待下单。请核对原单状态，不要重复创建。")}
        db.commit()
        return actions.serialize(action)
    action.status = "success"
    action.result = {"plan_sns": [plan["plan_sn"]], "verifiedAt": at.isoformat(), "verifiedBy": user.id,
        "plan_status": status,
        "note": ("已核实原采购计划已完成并恢复计划号；采购下单和到货进度等待单据同步，不代表货已到。未重复创建采购计划。"
                 if status == -2 else "已从领星核实原提交的采购计划并恢复门户记录；未重复创建采购计划。")}
    
    if not task.closed_at:
        from .supply_jobs import _workday_fn
        from .supply_tracking import deadline, PURCHASE_ORDER_DAYS
        task.purchase_stage = PURCHASE_SYNC_STAGE if status == -2 else "待采购下单"
        task.purchase_due_at = (None if status == -2 else deadline(stamp(plan["create_time"]), PURCHASE_ORDER_DAYS,
            _workday_fn(db, action.created_at.date())))
        task.status, task.responsibility = task.purchase_stage, "系统" if status == -2 else "进行中"
    db.add(RestockTrackEvent(task_id=task.id, event_type="采购结果核实", actor=user.full_name or user.username,
        after_json={"actionId": action.id, "planSn": plan["plan_sn"], "planStatus": status}, created_at=at))
    db.commit()
    return actions.serialize(action)


@router.post("/{action_id}/execute")
def execute(task_id: int, action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_action_router as api
    task = task_for(db, user, task_id)
    action = latest_action(db, task)
    if not action or action.id != action_id or action.payload.get("restockTaskId") != task.id:
        raise HTTPException(404, "该采购预览不属于当前任务或已被替换")
    if action.status != "prepared":
        return actions.serialize(action)
    if action.owner_id != user.id:
        raise HTTPException(403, "请由预览人确认提交，或重新预览")
    if task.version != action.payload["taskVersion"]:
        raise HTTPException(409, "任务已更新，请重新预览")
    qty = quantity(task)
    if qty != action.payload["request"]["data"][0]["quantity_plan"]:
        raise HTTPException(409, "采购数量已变化，请重新预览")
    if actions.now() - action.created_at > timedelta(minutes=30):
        raise HTTPException(409, "采购预览已过期，请重新预览")
    check_current(db, user, task, action.id)
    with api._get_engine().connect() as conn:
        offer = api.resolve(conn, db, user, identity(task))
        if api.identity_of(offer) != action.identity:
            raise HTTPException(409, "商品映射已变化，请重新预览")
        api.check_plan_destination(conn, db, user, action, offer, verify_link=True)
    
    result = actions.execute_plan(db, action, api.post_lingxing)
    task = db.query(RestockTrackTask).filter_by(id=task.id).with_for_update().one()
    db.refresh(task)
    if not task.closed_at and not (result["status"] == "success" and task.purchase_stage in ("采购在途", "已到货")):
        task.status = ((PURCHASE_SYNC_STAGE if result["result"].get("plan_status") == -2 else "待采购下单")
                       if result["status"] == "success" else "采购结果待核")
        task.purchase_stage = task.status
        task.responsibility = "进行中" if task.status == "待采购下单" else "系统"
        if task.status == "待采购下单":
            from .supply_jobs import _workday_fn
            from .supply_tracking import deadline, PURCHASE_ORDER_DAYS
            task.purchase_due_at = deadline(action.updated_at, PURCHASE_ORDER_DAYS,
                _workday_fn(db, action.updated_at.date()))
        else:
            task.purchase_due_at = None
    db.add(RestockTrackEvent(task_id=task.id, event_type="采购提交结果", actor=user.full_name or user.username,
        after_json={"actionId": action.id, "status": result["status"], "result": result["result"]},
        created_at=actions.now()))
    db.commit()
    return result


def pending_receipts(db, links):
    """Batch-read only task-created actions; no extra table query for old tasks."""
    ids = [link.doc_key for group in links.values() for link in group.values() if link.doc_type == LINK]
    result = {}
    for offset in range(0, len(ids), 500):
        for action in db.query(PurchaseAction).filter(PurchaseAction.id.in_(ids[offset:offset + 500])):
            result[action.id] = action
    return result


def receipt_status(purchase, links, actions_by_id):
    """Keep unresolved submissions open; let synchronized ERP evidence take over permanently."""
    known = {p["plan_sn"] for p in purchase.get("plans", [])}
    known.update(sn for o in purchase.get("orders", []) for sn in o.get("plan_sns", []))
    pending = None
    for link in links.values():
        action = actions_by_id.get(link.doc_key) if link.doc_type == LINK else None
        if not action or action.status not in ("running", "unknown", "success"):
            continue
        if action.status in ("running", "unknown"):
            return "采购结果待核"
        refs = set((action.result or {}).get("plan_sns", []))
        order_refs = {sn for order in purchase.get("orders", []) for sn in order.get("plan_sns", [])}
        if refs and refs <= order_refs:
            link.detail = {**(link.detail or {}), "ordersSynced": True}
        completed_refs = {p["plan_sn"] for p in purchase.get("plans", [])
                          if p.get("status_code") == -2 or p.get("status") == "已完成"}
        if (action.result or {}).get("plan_status") == -2 or (refs and refs <= completed_refs):
            if refs and refs <= order_refs:
                link.detail = {**(link.detail or {}), "synced": True}
            if not (link.detail or {}).get("ordersSynced"):
                return PURCHASE_SYNC_STAGE
            continue
        if refs and refs <= known:
            link.detail = {**(link.detail or {}), "synced": True}
        if not (link.detail or {}).get("synced"):
            pending = "待采购下单"
    return pending
