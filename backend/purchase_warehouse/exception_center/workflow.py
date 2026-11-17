"""原异常事实与处理范围分开；采购定意见，仓库核对整轮实物后收尾。"""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json

from sqlalchemy import inspect

from auth.utils import is_admin
from . import handoffs, service
from .models import (WarehouseException as ExceptionRow,
                     WarehouseExceptionResolution as Resolution,
                     WarehouseExceptionWorkEvent as Event,
                     WarehouseResolutionHandoff as Handoff)


class Conflict(ValueError):
    pass


def _hash(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), default=str).encode()).hexdigest()


def available(db):
    connection = db.connection()
    schema = connection.get_execution_options().get("schema_translate_map", {}).get(None)
    return inspect(connection).has_table(Event.__tablename__, schema=schema)


def _require(db):
    if not available(db):
        raise Conflict("新版异常处理尚未完成数据库升级，原记录未改变")


def _exception(db, eid, *, lock=False):
    q = db.query(ExceptionRow).filter_by(id=eid)
    if lock:
        q = q.populate_existing().with_for_update()
    exc = q.one_or_none()
    if exc is None:
        raise LookupError("异常单不存在")
    return exc


def _can_decide(exc, user):
    return bool(getattr(user, "is_active", True) and
                (is_admin(user) or exc.owner_user_id == user.id))


def _can_read(db, exc, user):
    from .router import _scope
    return _can_decide(exc, user) or handoffs._is_qc(db, user) or _scope(db, user) == "all"


def _qc(db, user):
    if not getattr(user, "is_active", True) or not handoffs._is_qc(db, user):
        raise PermissionError("本轮实物核对和恢复须由有质检权限的仓库人员操作")


def _request(db, request_id, action, data, user):
    event = db.query(Event).filter_by(request_id=str(request_id)).one_or_none()
    if event and (event.action != action or event.actor_id != user.id
                  or event.payload_sha256 != _hash(data)):
        raise Conflict("此请求已用于不同内容，请先核对原回执；原记录不会覆盖")
    return event


def _append(db, action, data, receipt, user, *, eid=None, uid=None, iid=None):
    event = Event(request_id=str(data["request_id"]), payload_sha256=_hash(data),
        exception_id=eid, unit_id=uid, qc_item_id=iid, action=action,
        actor_id=user.id, actor_name=handoffs.name_of(user), recorded_at=datetime.now(),
        payload_json=data, receipt_json=receipt)
    db.add(event)
    db.flush()
    event.receipt_json = {**receipt, "event_id": event.id,
        "recorded_by": event.actor_name, "recorded_at": event.recorded_at.isoformat()}
    return event.receipt_json


def _scope_events(db, eid):
    latest = {}
    for event in db.query(Event).filter_by(exception_id=eid, action="scope").order_by(Event.id):
        latest[event.payload_json.get("scope_item_id", event.qc_item_id)] = event
    return latest


def _scope_item_id(db, row):
    
    from purchase_warehouse.qc.quantity_models import WarehouseGoodsArrival
    arrival = db.get(WarehouseGoodsArrival, row.arrival_fact_id) if row.arrival_fact_id else None
    return arrival.origin_qc_item_id if arrival and arrival.origin_qc_item_id else row.id


def _related_units(db, eids):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    return {uid for uid, in db.query(Item.unit_id).filter(
        Item.exception_id.in_(eids), Item.unit_id.isnot(None))}


def _active_rounds(db, eids):
    units = _related_units(db, eids)
    if not units:
        return {}
    latest = {}
    for event in db.query(Event).filter(Event.unit_id.in_(units),
            Event.action.in_(("round_confirm", "round_restore"))).order_by(Event.id):
        latest[event.unit_id] = event
    return {uid: e for uid, e in latest.items() if e.action == "round_confirm"}


def assert_decision_editable(db, res, before, after):
    if not any(before.get(k) != after.get(k) for k in handoffs.PHYSICAL_FIELDS) or not available(db):
        return
    if any(any(a["resolution_id"] == res.id for a in e.receipt_json.get("allocations", []))
           for e in _active_rounds(db, [res.exception_id]).values()):
        raise handoffs.HandoffConflict("仓库已按原意见核对整轮并收尾；原货仍在场时，请先由仓库恢复原货质检，再更正实物去向")


def guard_original_goods_recovery(db, unit, rows, confirmation_event_id=None):
    """旧数量补救/复检入口不得绕开新版仓库核对，也不把旧终止历史重写。"""
    if not available(db):
        return
    event = _active_rounds(db, {r.exception_id for r in rows if r.exception_id}).get(unit.id)
    if event and confirmation_event_id != event.id:
        raise Conflict("这轮已由仓库按退货／报废意见核对收尾；请从原异常的本轮实物核对入口，确认原货仍在场后恢复")


def has_round_confirmation(db, unit_id, rows):
    return bool(available(db) and unit_id in _active_rounds(db,
                {r.exception_id for r in rows if r.exception_id}))


def _physical_rows(db, unit, rows):
    """按当前轮次的真实余量；未知不填0，不把整单采购量当实物。"""
    from purchase_warehouse.qc import quantity_batches
    data = quantity_batches.context(db, unit, rows)
    facts = {r["qc_item_id"]: r for r in data.get("rows", [])}
    result = {}
    for row in rows:
        fact = facts.get(row.id, {})
        quantity = row.quantity_actual
        if fact.get("arrival_id"):
            quantity = fact.get("remaining_quantity")
            if fact.get("completion_quantity_unknown"):
                quantity = None
        result[row.id] = (quantity, fact)
    return result, data


def _row_brief(db, row, physical, events):
    from purchase_warehouse.qc.termination import coverage_quantity
    from purchase_warehouse.receiving.models import WarehousePackage
    exc = db.get(ExceptionRow, row.exception_id) if row.exception_id else None
    original = coverage_quantity(row, exc) if exc else None
    event = events.get(_scope_item_id(db, row))
    extra = event.payload_json["additional_quantity"] if event else 0
    package = db.get(WarehousePackage, row.package_id) if row.package_id else None
    return {"qc_item_id": row.id, "unit_id": row.unit_id, "sku": row.sku,
        "order_sn": row.order_sn, "package_id": row.package_id,
        "logistics_no": row.logistics_no, "location": package.staging_location if package else None,
        "quantity": physical, "reported_quantity": original,
        "additional_quantity": extra, "scope_event_id": event.id if event else None,
        "covered_quantity": original + extra if original is not None else None,
        "exception_id": exc.id if exc else None,
        "owner_name": exc.owner_name if exc else None,
        "exception_status": exc.status if exc else None}


def exception_context(db, eid, user):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
    _require(db)
    exc = _exception(db, eid)
    if not _can_read(db, exc, user):
        raise PermissionError("这张异常单不在你的处理范围")
    scopes = _scope_events(db, eid)
    rows = db.query(Item).filter_by(exception_id=eid).order_by(Item.id).all()
    result = []
    for uid in sorted({r.unit_id for r in rows if r.unit_id}):
        unit = db.get(Unit, uid)
        if unit is None:
            continue
        selected = [r for r in rows if r.unit_id == uid]
        physical, _ = _physical_rows(db, unit, selected)
        result.extend({**_row_brief(db, r, physical[r.id][0], scopes),
                       "unit_status": unit.status, "inspection_round": unit.inspection_round,
                       "can_edit": _can_decide(exc, user) and exc.status not in ("已关闭", "待关闭复核")
                           and unit.status != "已终止" and not unit.board_no and not unit.board_loaded_at}
                      for r in selected)
    events = db.query(Event).filter(Event.exception_id == eid,
        Event.action.in_(("scope", "opinion_scope"))).order_by(Event.id).all()
    from . import resolution_scope
    opinions = []
    for res in db.query(Resolution).filter_by(exception_id=eid).order_by(Resolution.id):
        sources, event_id = resolution_scope.allocations(db, res)
        h = db.get(Handoff, res.id) if res.warehouse_handoff_required else None
        opinions.append({"id": res.id, "quantity": res.quantity, "allocations": sources,
            "scope_event_id": event_id, "decision_revision": h.decision_revision if h else 0,
            "sources": resolution_scope.options(db, exc, excluding=res.id)})
    return {"exception_id": eid, "reported_quantity": exc.quantity_exception,
        "actor": {"id": user.id, "name": handoffs.name_of(user)},
        "handling_quantity": service.handling_quantity(exc), "rows": result,
        "can_decide": _can_decide(exc, user), "can_check_round": handoffs._is_qc(db, user),
        "resolution_sources": opinions,
        "history": [{"id": e.id, "action": e.action, "qc_item_id": e.qc_item_id,
                     "additional_quantity": e.payload_json.get("additional_quantity"),
                     "receipt": e.receipt_json,
                     "by": e.actor_name, "at": e.recorded_at.isoformat()} for e in events]}


def _lock_round(db, uid):
    from purchase_warehouse.qc import service as qc, quantity_operations, procurement
    from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
    from purchase_warehouse.receiving.models import WarehousePackage
    
    packages = {pid for pid, in db.query(Item.package_id).filter_by(unit_id=uid) if pid}
    list(db.query(WarehousePackage).filter(WarehousePackage.id.in_(packages))
         .order_by(WarehousePackage.id).populate_existing().with_for_update())
    identity = db.query(Unit.plan_sn, Unit.target_sku).filter_by(id=uid).one_or_none()
    if identity and not procurement.try_lock_round(db, identity[0], identity[1]):
        raise Conflict("这轮正在被其他人保存，请稍后重新核对；本次未修改原记录")
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.exc import DBAPIError
        try:
            with db.begin_nested():
                db.query(Unit.id).filter_by(id=uid).with_for_update(nowait=True).one_or_none()
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) == "55P03":
                raise Conflict("这轮正在被其他人保存，请稍后重新核对") from exc
            raise
    unit = qc._lock_unit(db, uid)
    if unit is None:
        raise LookupError("质检单元不存在")
    rows = db.query(Item).filter_by(unit_id=uid).order_by(Item.id).populate_existing().all()
    if any(r.package_id and r.package_id not in packages for r in rows):
        raise Conflict("本轮箱货范围已变化，请重新读取后再核对")
    if quantity_operations.available(db):
        quantity_operations.lock_facts(db, rows)
    eids = sorted({r.exception_id for r in rows if r.exception_id})
    for eid in eids:
        _exception(db, eid, lock=True)
    list(db.query(Resolution).filter(Resolution.exception_id.in_(eids))
         .order_by(Resolution.id).populate_existing().with_for_update())
    list(db.query(Handoff).filter(Handoff.exception_id.in_(eids))
         .order_by(Handoff.resolution_id).populate_existing().with_for_update())
    return unit, rows


def set_scope(db, eid, request, user):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    _require(db)
    from purchase_warehouse.qc.quantity_batches import lock_request
    lock_request(db, request.request_id)
    row = db.get(Item, request.qc_item_id)
    if row is None or not row.unit_id:
        raise LookupError("原质检货品不存在")
    unit, rows = _lock_round(db, row.unit_id)
    row = next((r for r in rows if r.id == request.qc_item_id), None)
    if row is None or row.exception_id != eid:
        raise Conflict("这件货不再属于当前异常，请重新读取核对")
    exc = _exception(db, eid, lock=True)
    if not _can_decide(exc, user):
        raise PermissionError("额外处理范围由该异常的采购或运营负责人确认")
    data = request.model_dump(mode="json") | {"exception_id": eid, "scope_item_id": _scope_item_id(db, row)}
    saved = _request(db, request.request_id, "scope", data, user)
    if saved:
        return saved.receipt_json
    if exc.status in ("已关闭", "待关闭复核") or unit.status == "已终止" or unit.board_no or unit.board_loaded_at:
        raise Conflict("此记录已进入后续流程，请先核对并恢复原货范围，不直接改写历史")
    latest = _scope_events(db, eid)
    previous = latest.get(_scope_item_id(db, row))
    if request.expected_event_id != (previous.id if previous else None):
        raise Conflict("处理范围已被更新，请保留输入并重新核对")
    physical, _ = _physical_rows(db, unit, rows)
    brief = _row_brief(db, row, physical[row.id][0], latest)
    if brief["reported_quantity"] is None:
        raise Conflict("原不良数量与本到货行的关系未核清，不能用整单异常数代替本轮范围")
    covered = brief["reported_quantity"] + request.additional_quantity
    if brief["quantity"] is not None and covered > brief["quantity"]:
        raise Conflict("处理范围超过本轮已记录实物数量，请先核对原实收及本轮范围")
    extra = sum(e.payload_json["additional_quantity"] for e in latest.values())
    limit = exc.quantity_exception + extra - brief["additional_quantity"] + request.additional_quantity
    if service.allocated_quantity(db, eid) > limit:
        raise Conflict("已有处理意见超过更正后的范围，请先核对原意见，不能删减已分配的实物")
    from . import resolution_scope
    source_id = _scope_item_id(db, row)
    allocated_here = 0
    for resolution in db.query(Resolution).filter_by(exception_id=eid):
        sources, _ = resolution_scope.allocations(db, resolution)
        allocated_here += sum(s["quantity"] for s in sources or [] if s["qc_item_id"] == source_id)
    if allocated_here > covered:
        raise Conflict("该批已有处理意见超过更正后的范围，请先核对原意见，其他批的范围不能抵扣")
    exc.handling_quantity = limit
    receipt = {"exception_id": eid, "qc_item_id": row.id,
               "additional_quantity": request.additional_quantity, "handling_quantity": limit}
    return _append(db, "scope", data, receipt, user, eid=eid, uid=unit.id, iid=row.id)


def _round_data(db, unit, rows):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
    from purchase_warehouse.qc.termination import STOPPABLE
    physical, quantity_data = _physical_rows(db, unit, rows)
    eids = sorted({r.exception_id for r in rows if r.exception_id})
    scopes = {iid: event for eid in eids for iid, event in _scope_events(db, eid).items()}
    briefs = [_row_brief(db, r, physical[r.id][0], scopes) for r in rows]
    active = _active_rounds(db, eids)
    current = active.get(unit.id)
    reserved = defaultdict(int)
    for uid, event in active.items():
        if uid != unit.id:
            for allocation in event.receipt_json.get("allocations", []):
                reserved[(allocation["resolution_id"], allocation.get("source_qc_item_id"))] += allocation["quantity"]
    resolutions = db.query(Resolution).filter(Resolution.exception_id.in_(eids)).order_by(Resolution.id).all()
    opinions = []
    from . import resolution_scope
    for r in resolutions:
        h = db.get(Handoff, r.id) if r.warehouse_handoff_required else None
        sources, _ = resolution_scope.allocations(db, r)
        opinions.append({"id": r.id, "exception_id": r.exception_id, "quantity": r.quantity,
            "return_decision": r.return_decision, "resupply_decision": r.resupply_decision,
            "goods_disposition": r.goods_disposition, "warehouse_instruction": r.warehouse_instruction,
            "decision_revision": h.decision_revision if h else 0,
            "revision": h.revision if h else 0, "return_done": r.return_done,
            "manual_return_done": handoffs.manual_done(r, "return"),
            "completed_quantity": h.completed_quantity if h else None,
            "warehouse_result_done": r.warehouse_result_done,
            "return_tracking_no": r.return_tracking_no,
            "source_allocations": sources})
    reasons = []
    from purchase_warehouse.qc import quantity_operations
    if not quantity_data.get("available") or not quantity_operations.available(db):
        reasons.append("本轮数量与原货恢复功能尚未完成升级，先保留原任务")
    if unit.status not in STOPPABLE:
        reasons.append("本轮已结束" if current else "仅尚未完成的本轮质检可核对收尾")
    if unit.board_no or unit.board_loaded_at:
        reasons.append("本轮已进入上板或后续环节")
    if not rows:
        reasons.append("本轮没有可核对的货品")
    arrivals = {r.arrival_fact_id for r in rows if r.arrival_fact_id}
    sibling = db.query(Item.id).join(Unit, Unit.id == Item.unit_id).filter(
        Item.arrival_fact_id.in_(arrivals), Item.unit_id != unit.id,
        Unit.status.notin_(("质检完成", "待运营确认", "已终止"))).first() if arrivals else None
    if sibling:
        reasons.append("同批原货还有另一轮正在处理，请先核对实物范围")
    needed = defaultdict(int)
    for b in briefs:
        fact = physical[b["qc_item_id"]][1]
        if fact.get("voided") or fact.get("work_closed") or fact.get("assignment_status") not in (None, "confirmed"):
            reasons.append(f"{b['sku']} 的实物记录已收尾、撤销或采购归属待核实")
        if not b["exception_id"] or b["reported_quantity"] is None:
            reasons.append(f"{b['sku']} 尚未关联明确的原异常范围")
        elif b["quantity"] is None:
            reasons.append(f"{b['sku']} 本轮实物数量未记录，先保留意见和原任务，核实后再收尾")
        elif b["quantity"] <= 0:
            reasons.append(f"{b['sku']} 本轮未记录可核对的正数实物")
        elif b["covered_quantity"] != b["quantity"]:
            reasons.append(f"{b['sku']} 原异常及额外处理范围尚未覆盖本轮 {b['quantity']} 件")
        else:
            source = next(r for r in rows if r.id == b["qc_item_id"])
            needed[(b["exception_id"], _scope_item_id(db, source))] += b["quantity"]
    allocations = []
    for (eid, source_id), quantity in needed.items():
        for opinion in opinions:
            if opinion["exception_id"] != eid or not (opinion["return_decision"] or opinion["goods_disposition"] == "报废"):
                continue
            assigned = next((s["quantity"] for s in opinion["source_allocations"] or []
                             if s["qc_item_id"] == source_id), 0)
            take = min(quantity, max(0, assigned - reserved[(opinion["id"], source_id)]))
            if take:
                allocations.append({"resolution_id": opinion["id"], "exception_id": eid,
                    "source_qc_item_id": source_id,
                    "quantity": take, "decision_revision": opinion["decision_revision"]})
                quantity -= take
        if quantity:
            reasons.append(f"异常 #{eid} 的退货／报废意见未覆盖本轮全部实物，或同一份数量已用于其他轮次")
    version = _hash({"unit_id": unit.id, "status": unit.status, "board": unit.board_no,
        "rows": briefs, "facts": quantity_data, "opinions": opinions,
        "active": {uid: event.id for uid, event in active.items()}})
    return {"unit_id": unit.id, "target_sku": unit.target_sku, "status": unit.status,
        "inspection_round": unit.inspection_round, "rows": briefs, "opinions": opinions,
        "version": version, "can_confirm": not reasons, "blocked_reasons": list(dict.fromkeys(reasons)),
        "allocations": allocations, "confirmation": current.receipt_json if current else None,
        "quantity_revision": quantity_data.get("revision", 0)}


def round_context(db, uid, user):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
    _qc(db, user)
    _require(db)
    unit = db.get(Unit, uid)
    if unit is None:
        raise LookupError("质检单元不存在")
    rows = db.query(Item).filter_by(unit_id=uid).order_by(Item.id).all()
    data = _round_data(db, unit, rows)
    events = db.query(Event).filter(Event.unit_id == uid,
        Event.action.in_(("round_confirm", "round_restore"))).order_by(Event.id).all()
    data["history"] = [{"action": e.action, "by": e.actor_name, "at": e.recorded_at.isoformat(),
                        "receipt": e.receipt_json} for e in events]
    data["actor"] = {"id": user.id, "name": handoffs.name_of(user)}
    used = {a["resolution_id"] for a in (data["confirmation"] or {}).get("allocations", [])}
    physically_handled = any(r["id"] in used and (r["return_done"] or r["manual_return_done"]
        or r["return_tracking_no"] or r["warehouse_result_done"] or (r["completed_quantity"] or 0) > 0)
        for r in data["opinions"])
    data["can_restore"] = bool(data["confirmation"] and not physically_handled)
    data["restore_blocked_reason"] = "原意见已有实际办理事实，请先从原意见核对并更正实际结果" if physically_handled else None
    data["restored_unit_id"] = next((e.receipt_json.get("remaining_unit_id") for e in reversed(events)
                                     if e.action == "round_restore"), None)
    return data


def confirm_round(db, uid, request, user):
    from purchase_warehouse.qc import service as qc, quantity_operations
    from purchase_warehouse.qc.termination import TERMINATED
    _qc(db, user)
    _require(db)
    from purchase_warehouse.qc.quantity_batches import lock_request
    lock_request(db, request.request_id)
    unit, rows = _lock_round(db, uid)
    data = request.model_dump(mode="json") | {"unit_id": uid}
    saved = _request(db, request.request_id, "round_confirm", data, user)
    if saved:
        return saved.receipt_json
    current = _round_data(db, unit, rows)
    if request.expected_version != current["version"]:
        raise Conflict("本轮实物、采购意见或范围已变化，请重新读取核对；原确认未执行")
    if not request.confirmed_all_goods:
        raise Conflict("请先按箱和货品核对本轮全部实物")
    if not current["can_confirm"]:
        raise Conflict("；".join(current["blocked_reasons"]))
    if request.draft is not None:
        if request.evidence_version != qc.unit_evidence_version(unit):
            raise Conflict("原质检资料已被更新，请返回原任务核对，当前填写内容保留")
        qc.save_unit_evidence(unit, request.draft.model_dump(exclude_unset=True))
    reason = "仓库已逐箱逐项核对：原异常退货／报废意见覆盖本轮全部实物；实际办理仍在原异常单跟进"
    if not qc._record_review_event(db, unit, action="terminate", user=user, via="web", at=datetime.now(), reason=reason):
        raise Conflict("本轮核对记录未能保存，原质检待办保留")
    cards = qc._sent_card_ids(unit)
    qc._deactivate_review_msg(db, unit)
    unit.status, unit.updated_at = TERMINATED, datetime.now()
    unit.qc_user_id, unit.qc_user_name = qc._who(user)
    for row in rows:
        row.status = TERMINATED
    quantity_operations.mark_exception_disposition(db, rows, uid, user)
    receipt = {"unit_id": uid, "status": TERMINATED, "rows": current["rows"],
               "allocations": current["allocations"], "card_message_ids": cards,
               "message": "本轮已移到质检历史；退货、报废和补发仍在原异常单办理"}
    return _append(db, "round_confirm", data, receipt, user,
                   eid=next((r.exception_id for r in rows if r.exception_id), None), uid=uid)


def restore_round(db, uid, request, user):
    from uuid import UUID
    from purchase_warehouse.qc import quantity_operations
    from purchase_warehouse.qc.quantity_schemas import QuantityRecoverRequest
    _qc(db, user)
    _require(db)
    from purchase_warehouse.qc.quantity_batches import lock_request
    lock_request(db, request.request_id)
    unit, rows = _lock_round(db, uid)
    data = request.model_dump(mode="json") | {"unit_id": uid}
    saved = _request(db, request.request_id, "round_restore", data, user)
    if saved:
        return saved.receipt_json
    current = _round_data(db, unit, rows)
    if request.expected_version != current["version"]:
        raise Conflict("原意见或实物状态已变化，请重新核对后恢复")
    if not request.confirmed_all_goods or not current["confirmation"] or unit.status != "已终止":
        raise Conflict("请先核对原收尾记录，并确认本轮原货仍在场需要继续质检")
    used = {a["resolution_id"] for a in current["confirmation"]["allocations"]}
    for opinion in current["opinions"]:
        if opinion["id"] in used and (opinion["return_done"] or opinion["manual_return_done"]
                or opinion["return_tracking_no"] or opinion["warehouse_result_done"]
                or (opinion["completed_quantity"] or 0) > 0):
            raise Conflict("原意见已有实际办理或人工完成事实，不能把已处理的货直接恢复；请先通过原意见核对并更正实际结果")
    if not quantity_operations.available(db):
        raise Conflict("原货恢复尚未完成数量补救升级，原记录保留")
    response = quantity_operations.recover(db, uid, QuantityRecoverRequest(
        request_id=UUID(str(request.request_id)), expected_revision=current["quantity_revision"],
        action="restore_exception", qc_item_ids=[r.id for r in rows]), user,
        confirmed_exception_event_id=current["confirmation"]["event_id"])
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    target = response.get("remaining_unit_id")
    sources = {r.arrival_fact_id: r for r in rows}
    for row in db.query(Item).filter_by(unit_id=target).all() if target else []:
        source = sources.get(row.arrival_fact_id)
        if source is not None:
            row.exception_id, row.exception_quantity = source.exception_id, source.exception_quantity
    receipt = {"unit_id": uid, "remaining_unit_id": response.get("remaining_unit_id"),
               "confirmation_event_id": current["confirmation"]["event_id"],
               "message": "原收尾历史保留，原货已恢复待检；未新增实收或执行领星业务"}
    return _append(db, "round_restore", data, receipt, user,
                   eid=next((r.exception_id for r in rows if r.exception_id), None), uid=uid)


def request_status(db, request_id, user):
    _require(db)
    event = db.query(Event).filter_by(request_id=str(request_id)).one_or_none()
    if event is None:
        return {"found": False}
    exc = db.get(ExceptionRow, event.exception_id) if event.exception_id else None
    if event.actor_id != user.id and not (exc and _can_read(db, exc, user)):
        raise PermissionError("不能读取他人的请求回执")
    return {"found": True, "receipt": event.receipt_json}


def report_exception(db, iid, payload, user, *, notify=True):
    """新版客户端每次上报有固定凭据；不同到货行的同类不良各记一次。"""
    from auth.models import User
    from purchase_warehouse.qc import service as qc
    _qc(db, user)
    _require(db)
    from purchase_warehouse.qc.quantity_batches import lock_request
    lock_request(db, payload["request_id"])
    data = {**payload, "request_id": str(payload["request_id"]), "qc_item_id": iid}
    saved = _request(db, payload["request_id"], "report", data, user)
    if saved:
        return {**saved.receipt_json, "already_recorded": True, "message": None, "card_message_ids": []}
    row = qc._lock_item_for_edit(db, iid)
    
    saved = _request(db, payload["request_id"], "report", data, user)
    if saved:
        return {**saved.receipt_json, "already_recorded": True, "message": None, "card_message_ids": []}
    owner = db.get(User, payload.get("owner_user_id"))
    if owner is None or not owner.is_active:
        raise Conflict("处理人不存在或已停用，请重新选择")
    fresh = not row.exception_id and payload.get("kind") in ("质量不良", "错货")
    if row.exception_id and row.exception_quantity is not None and payload.get("kind") in ("质量不良", "错货"):
        if payload.get("quantity_exception") != row.exception_quantity:
            raise Conflict("本批已记录不良数量，请先核对原异常；新增处理范围由采购或运营在原异常单确认，不能覆盖原报数")
    payload = {**payload, "owner_name": owner.full_name or owner.username}
    result = qc._report_exception(db, iid, payload, user, notify=notify, new_source_fact=fresh)
    if result is None:
        return None
    receipt = {k: v for k, v in result.items() if k not in ("message", "card_message_ids")}
    receipt = _append(db, "report", data, receipt, user, eid=result["exception_id"], uid=row.unit_id, iid=iid)
    return {**result, **receipt}


def create_resolution(db, eid, request, user):
    from purchase_warehouse.qc.quantity_batches import lock_request
    _require(db); lock_request(db, request.request_id)
    exc = _exception(db, eid, lock=True)
    if not _can_decide(exc, user):
        raise PermissionError("只有原异常负责人或管理员可以记录处理意见")
    data = request.model_dump(mode="json") | {"exception_id": eid}
    saved = _request(db, request.request_id, "resolution_create", data, user)
    if saved:
        res = db.get(Resolution, saved.receipt_json["resolution_id"])
        res._already_recorded = True
        res._warehouse_notification = None
        return res
    res = service._add_resolution(db, eid, request, user)
    _append(db, "resolution_create", data, {"resolution_id": res.id, "exception_id": eid}, user, eid=eid)
    return res
