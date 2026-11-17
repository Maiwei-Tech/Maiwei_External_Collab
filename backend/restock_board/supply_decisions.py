"""运营处理：只保存门户决定，不创建采购、发货或通知。"""
from datetime import date, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm.exc import StaleDataError

from restock_board import supply_tracking as rules
from restock_board.supply_jobs import jsonable, now_cn, _workday_fn
from restock_board.supply_quantity_evidence import build_quantity_evidence, evidence_matches_task, number
from restock_board.fba_history_fallback import fetch_history_fallback
from restock_board.supply_tracking_models import RestockTrackEvent, RestockTrackTask


class Quantities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    air: StrictInt = Field(ge=0, le=1000000)
    kahang: StrictInt = Field(ge=0, le=1000000)
    sea: StrictInt = Field(ge=0, le=1000000)


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: StrictInt = Field(ge=1)
    action: Literal["改量", "暂缓", "不补", "确认"]
    reason: str = Field(default="", max_length=1000)
    reviewDate: date | None = None
    buy: Quantities | None = None
    local: Quantities | None = None
    supplyChecked: StrictBool = False

    @model_validator(mode="after")
    def complete(self):
        if self.action != "确认" and not self.reason:
            raise ValueError("请填写处理原因")
        if self.action == "确认":
            if not self.supplyChecked:
                raise ValueError("请先核对已有采购和发货，再确认建议")
            if self.buy is not None or self.local is not None:
                raise ValueError("确认直接使用上游建议数量；需要改数量请选择改量")
        if self.action in ("暂缓", "不补") and self.reviewDate is None:
            raise ValueError("暂缓或不补必须填写复核日期")
        if self.action == "改量":
            if self.buy is None or self.local is None or not self.supplyChecked:
                raise ValueError("改量必须填写全部渠道数量并勾选已人工核对")
            if sum(self.buy.model_dump().values()) + sum(self.local.model_dump().values()) <= 0:
                raise ValueError("改量合计必须大于0；无需补货请选择不补")
        return self


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    taskId: StrictInt = Field(ge=1)
    version: StrictInt = Field(ge=1)


class LocalDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: StrictInt = Field(ge=1)
    local: Quantities
    reason: str = Field(min_length=1, max_length=1000)
    supplyChecked: StrictBool


def can_review_local(task, scope):
    info = task.decision_json or {}
    return (scope.can_write(task) and not task.closed_at and task.category != "系统问题"
            and task.owner_user_id is not None and task.decision in ("确认", "改量")
            and bool(task.purchase_stage or task.ship_stage)
            and (sum((info.get("local") or {}).values()) > 0 or
                 ((task.latest_json or {}).get("local_total") or 0) > 0))


class BatchDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    items: list[BatchItem] = Field(min_length=1, max_length=50)
    action: Literal["暂缓", "不补"]
    reason: str = Field(min_length=1, max_length=1000)
    reviewDate: date

    @model_validator(mode="after")
    def unique(self):
        if len({i.taskId for i in self.items}) != len(self.items):
            raise ValueError("同一任务不能重复提交")
        return self


def blocked_reason(task, scope):
    if not scope.can_write(task):
        return "仅负责人或管理员可保存决定；其他授权人员只读"
    if task.closed_at:
        return "任务已关闭"
    if task.purchase_stage == "采购结果待核":
        return "采购已提交且结果待核，请先读取原结果，不要重复安排"
    if task.category == "系统问题" or not task.owner_user_id:
        return "请先核对任务数据和负责人"
    if rules.in_execution(task.purchase_stage, task.ship_stage) or task.category in ("采购在途", "物流在途"):
        return "任务已有在执行的采购或发货，请跟踪单据进度"
    return None


def decision_status(task, now, is_workday):
    """执行证据仍优先；复核到期继续挂原任务，不清除历史决定。"""
    info = task.decision_json or {}
    if task.decision in ("暂缓", "不补"):
        if info.get("reviewDate") and info["reviewDate"] <= now.date().isoformat():
            review_due = datetime.combine(date.fromisoformat(info["reviewDate"]), rules.DUE_TIME)
            return "待复核", "运营" if now > review_due else "进行中"
        return "已暂缓 / 不补", "已处理"
    if task.decision in ("改量", "确认"):
        if info.get("reviewExpired") or not info.get("decidedAt"):
            return "待复核", "进行中"
        start = datetime.fromisoformat(info["decidedAt"])
        if sum((info.get("buy") or {}).values()) > 0 and not task.purchase_stage:
            due = rules.deadline(start, 1, is_workday)
            return "待提采购计划", "运营" if now > due else "进行中"
        if sum((info.get("local") or {}).values()) > 0 and not task.ship_stage:
            due = rules.deadline(start, 2, is_workday)
            return "待提交发货", "运营" if now > due else "进行中"
    return None


def refresh_decision(task, now, is_workday):
    if (task.category in ("系统问题", "采购在途", "物流在途") or not task.owner_user_id
            or rules.in_execution(task.purchase_stage, task.ship_stage)):
        return
    result = decision_status(task, now, is_workday)
    if result:
        task.status, task.responsibility = result


def read_current_snapshot(task, today, *, allow_existing_execution=False, allowed_shipping_instances=()):
    from mwkj2_api import inventory_router as inv
    from restock_board import supply_evidence as ev
    try:
        with inv._get_engine().connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            rows = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ *
                FROM restock_suggestion_daily_snapshot
                WHERE snapshot_date=:day AND shop=:shop AND asin=:asin AND seller_sku=:sku LIMIT 2"""),
                dict(day=today, shop=task.store_name, asin=task.asin, sku=task.seller_sku)).mappings().all()
            if len(rows) != 1 or not evidence_matches_task(rows[0], task.latest_json or {}):
                raise HTTPException(409, "当前快照与任务数据不一致，请先更新任务并重新核对；未保存决定")
            row = rows[0]
            saved = task.latest_json or {}
            frozen = saved.get("quantity_evidence")
            current = build_quantity_evidence(row)
            if (not isinstance(frozen, dict) or not all(frozen.get(k) for k in ("source", "facts", "channels"))
                    or current["source"]["snapshotId"] is None or not row.get("generated_at")
                    or current["source"]["snapshotDate"] != today.isoformat()):
                raise HTTPException(409, "任务缺少同版本冻结的库存和供应依据，请更新任务后重新核对；未保存决定")
            
            if any(frozen.get(k) != current[k] for k in ("source", "facts", "channels")):
                raise HTTPException(409, "快照版本、库存或供应依据已变化（含本地仓/可分配及已有计划），请更新任务后重新核对；未保存决定")
            local = (number(row.get("local_stock")), number(inv._restock_payload(row.get("payload_json")).get("freeLocal")))
            if any(value is None or value < 0 for value in local):
                raise HTTPException(409, "本地仓库存或可分配数量缺少有效冻结依据，不能按零处理；未保存决定")
            key = ev.offer_key(task.sid, task.asin, task.seller_sku)
            fba = ev.load_fba(conn, {task.sid}).get(key)
            if (not fba or not fba.get("synced_at") or not row.get("generated_at")
                    or fba["synced_at"].date() != today or fba["synced_at"] < row["generated_at"]
                    or fba["available"] != (task.latest_json or {}).get("fba_available")):
                raise HTTPException(409, "FBA库存已变化或尚未同步，请更新任务后重新核对；未保存决定")
            
            
            
            history_key = (str(task.sid), task.asin, task.seller_sku)
            baseline = fetch_history_fallback(
                conn, [history_key], now=row["generated_at"], max_execution_time_ms=3000).get(history_key)
            if (not baseline or baseline["Sync_Time"].date() != today
                    or baseline["Sync_Time"] > row["generated_at"]
                    or baseline["FBA_Sellable"] != saved.get("fba_available")):
                raise HTTPException(409, "FBA同日历史供应基准缺失或与冻结库存不一致，无法核对已有供应；未保存决定")
            inbound = sum(baseline[k] for k in ("Inbound_Working", "Inbound_Shipped", "Inbound_Receiving"))
            if number(fba.get("inbound")) != inbound:
                raise HTTPException(409, "FBA供应已变化或无法核对（计划中、已发出、接收中），请更新任务后重新核对；未保存决定")
            purchase = ev.purchase_for_task(ev.load_purchase(conn, {task.local_sku.casefold(): task.opened_at.date()}),
                                            task.local_sku, task.opened_at)
            ship = ev.ship_for_task(ev.load_shipping(conn, {task.local_sku}, task.opened_at.date(), today),
                                    task.store_name, task.local_sku, task.seller_sku, task.opened_at)
            
            workday = lambda d: d.weekday() < 5  
            p_stage = rules.purchase_progress(purchase, today, workday)[0]
            s_stage = rules.ship_progress(ship, workday, fba_inbound=fba["inbound"])[0]
            unknown_shipping = s_stage in rules.OPEN_SHIP and any(
                a.get("instance_code") not in allowed_shipping_instances for a in ship.get("approvals", []))
            if allow_existing_execution and unknown_shipping:
                raise HTTPException(409, "已有发货审批未核对到原发货计划，请先核对关联和已安排数量，再安排剩余货物")
            if (rules.in_execution(p_stage, s_stage) and not allow_existing_execution) or unknown_shipping:
                raise HTTPException(409, "已出现新的采购或发货执行记录，请更新任务后查看进度；未保存决定")
    except SQLAlchemyError as exc:
        raise HTTPException(503, "当前备货数据读取失败，未保存决定") from exc
    return row


def save_local_decision(db, task_id, body, user, scope):
    """Recheck only local totals; submitted procurement and issued plans stay frozen."""
    task = scope.query(db.query(RestockTrackTask)).filter_by(id=task_id).with_for_update().first()
    if task is None:
        raise HTTPException(404, "补货任务不存在或不在授权范围")
    if not can_review_local(task, scope):
        raise HTTPException(403 if not scope.can_write(task) else 409, "当前任务不能单独复核本地发货量，请核对任务和执行进度")
    if task.version != body.version:
        raise HTTPException(409, "任务已更新，请重新加载并核对本地发货量")
    if not body.supplyChecked:
        raise HTTPException(422, "请核对库存、已有发货计划和本次发货总量")
    from .supply_portal_shipping import local_plan_context
    context = local_plan_context(db, [task])[task.id]
    allocated = context["allocated"]
    quantities = body.local.model_dump()
    if any(quantities[lane] < allocated[lane] for lane in allocated):
        raise HTTPException(409, "本地发货总确认量不能小于已有计划安排量；未提交审批的计划需先取消后再调整")
    now = now_cn()
    verified = read_current_snapshot(task, now.date(), allow_existing_execution=True,
                                     allowed_shipping_instances=context["instances"])
    before = {"decision": task.decision, "decisionInfo": task.decision_json}
    task.decision_json = {**(task.decision_json or {}), "local": quantities,
        "localDecidedAt": now.isoformat(), "localReviewReason": body.reason,
        "localReviewedBy": user.full_name or user.username, "localReviewerUserId": user.id, "reviewExpired": False,
        "snapshotDate": str(verified["snapshot_date"]), "snapshotId": verified["id"],
        "generatedAt": str(verified["generated_at"])}
    from .supply_state import projection
    state = projection(task, now, _workday_fn(db, now.date()))
    task.status, task.responsibility = state["status"], state["responsibility"]
    task.not_needed_since = None
    db.add(RestockTrackEvent(task_id=task.id, event_type="本地发货复核", before_json=jsonable(before),
        after_json=jsonable({"decision": task.decision, "decisionInfo": task.decision_json,
                             "allocatedLocal": allocated}), actor=user.full_name or user.username, created_at=now))
    try:
        db.commit()
    except StaleDataError as exc:
        db.rollback()
        raise HTTPException(409, "任务被同时更新，请重新加载并核对") from exc
    return task


def save_decision(db, task_id, body, user, scope):
    task = scope.query(db.query(RestockTrackTask)).filter(RestockTrackTask.id == task_id).with_for_update().first()
    if task is None:
        raise HTTPException(404, "补货任务不存在或不在授权范围")
    from .supply_purchase import latest_action
    purchase_action = latest_action(db, task)
    if purchase_action and purchase_action.status in ("running", "unknown", "success"):
        raise HTTPException(409, "任务已提交采购，请先核对采购结果，不能覆盖原执行决定")
    why = blocked_reason(task, scope)
    if why:
        raise HTTPException(403 if not scope.can_write(task) else 409, why)
    if task.version != body.version:
        raise HTTPException(409, "任务已被更新，请重新加载并核对后保存")
    now = now_cn()
    if body.action in ("暂缓", "不补") and body.reviewDate <= now.date():
        raise HTTPException(422, "复核日期必须晚于今天")
    verified = None
    buy, local = body.buy, body.local
    if body.action == "确认":
        try:
            buy = Quantities.model_validate((task.latest_json or {}).get("buy"))
            local = Quantities.model_validate((task.latest_json or {}).get("local"))
        except ValidationError as exc:
            raise HTTPException(409, "上游建议数量缺失或格式不正确，请更新任务后重试") from exc
        if sum(buy.model_dump().values()) + sum(local.model_dump().values()) <= 0:
            raise HTTPException(409, "上游建议为0件，请选择不补、暂缓或人工改量")
    if body.action in ("改量", "确认"):
        if not task.local_sku:
            raise HTTPException(409, "本地SKU缺失，不能核对已有供应")
        verified = read_current_snapshot(task, now.date())
    before = {"decision": task.decision, "decisionInfo": task.decision_json, "status": task.status}
    info = {"reason": body.reason or "按上游备货建议确认", "reviewDate": body.reviewDate.isoformat() if body.reviewDate else None,
            "actor": user.full_name or user.username, "actorUserId": user.id, "decidedAt": now.isoformat(),
            "reviewExpired": False}
    if body.action in ("改量", "确认"):
        info.update(buy=buy.model_dump(), local=local.model_dump(), supplyChecked=True,
                    quantitySource="upstream" if body.action == "确认" else "operator",
                    snapshotDate=str(verified["snapshot_date"]), snapshotId=verified["id"],
                    generatedAt=str(verified["generated_at"]),
                    systemQuantities={"buy": (task.latest_json or {}).get("buy"),
                                      "local": (task.latest_json or {}).get("local")})
    workday = _workday_fn(db, now.date())
    if body.action in ("暂缓", "不补"):
        info["actionDueAt"] = datetime.combine(body.reviewDate, rules.DUE_TIME).isoformat()
    else:
        days = 1 if sum(info["buy"].values()) > 0 else 2
        info["actionDueAt"] = rules.deadline(now, days, workday).isoformat()
    task.decision, task.decision_json = body.action, info
    
    task.not_needed_since = None
    refresh_decision(task, now, workday)
    db.add(RestockTrackEvent(task_id=task.id, event_type="运营决定", before_json=before,
        after_json=jsonable({"decision": task.decision, "decisionInfo": info, "status": task.status}),
        actor=info["actor"], created_at=now))
    try:
        db.commit()
    except StaleDataError as exc:
        db.rollback()
        raise HTTPException(409, "任务同时被其他操作更新，请重新加载后再保存") from exc
    return task
