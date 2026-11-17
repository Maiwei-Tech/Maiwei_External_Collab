"""A方案现场事实保存与原记录补救；不执行领星或库存业务。"""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import case, func, or_, select, text

from .models import WarehouseQcItem, WarehouseQcUnit
from .quantity_models import (WarehouseGoodsArrival, WarehouseQcQuantityBatch,
    WarehousePurchaseArrivalJudgement, WarehouseQuantityOperation)


def available(db):
    from sqlalchemy.exc import DBAPIError
    try:
        with db.begin_nested():
            db.query(WarehouseQuantityOperation.request_id).limit(0).all()
            db.query(WarehousePurchaseArrivalJudgement.id).limit(0).all()
        return True
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return False
        raise


def _require(db):
    if not available(db):
        raise ValueError("现场记录补救功能尚未完成数据库升级，本次内容未保存")


def _data(value):
    return value.model_dump(mode="json", exclude_unset=True) if hasattr(value, "model_dump") else value


def _safe(value):
    if isinstance(value, dict):
        return {k: _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, (datetime, Decimal)):
        return str(value)
    return value


def snapshot(db, rows, batch=None):
    ids = {r.arrival_fact_id for r in rows if r.arrival_fact_id}
    arrivals = db.query(WarehouseGoodsArrival).filter(WarehouseGoodsArrival.id.in_(ids)).all()
    return _safe({"arrivals": [{c.name: getattr(a, c.name) for c in a.__table__.columns}
                               for a in arrivals],
        "batch": ({c.name: getattr(batch, c.name) for c in batch.__table__.columns} if batch else None)})


def current_judgements(db, pairs):
    if not pairs or not available(db):
        return {}
    orders = {p[0] for p in pairs if p[0]}
    records = {(r.order_sn, r.item_id): r for r in db.query(WarehousePurchaseArrivalJudgement)
            .filter(WarehousePurchaseArrivalJudgement.order_sn.in_(orders))
            if (r.order_sn, r.item_id) in pairs}
    arrivals = {a.id: a for a in db.query(WarehouseGoodsArrival).filter(
        WarehouseGoodsArrival.id.in_({r.source_arrival_id for r in records.values()}))}
    from types import SimpleNamespace
    return {key: record if (record.source_arrival_id in arrivals
            and arrivals[record.source_arrival_id].assignment_status == "confirmed"
            and not arrivals[record.source_arrival_id].is_void
            and (arrivals[record.source_arrival_id].order_sn, arrivals[record.source_arrival_id].item_id) == key)
            else SimpleNamespace(judgement="unknown", revision=record.revision)
            for key, record in records.items()}


def set_judgement(db, arrival, state, user, *, expected_revision=None):
    """新来货重置unknown；原余货无显式修改时不触碰当前PO判断。"""
    if arrival.assignment_status != "confirmed" or not arrival.order_sn or arrival.item_id is None:
        arrival.arrival_judgement = state
        return
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"warehouse-arrival-judgement:{arrival.order_sn}:{arrival.item_id}"})
    record = (db.query(WarehousePurchaseArrivalJudgement).filter_by(
        order_sn=arrival.order_sn, item_id=arrival.item_id).with_for_update().one_or_none())
    if expected_revision is not None and expected_revision != (record.revision if record else 0):
        from .quantity_batches import QuantityConflict
        raise QuantityConflict("这款货的到货判断已被新来货或其他人更新，请保留输入并核对当前判断")
    if record is None:
        record = WarehousePurchaseArrivalJudgement(order_sn=arrival.order_sn, item_id=arrival.item_id,
            judgement=state, revision=1, changed_at=datetime.now())
        db.add(record)
    else:
        record.revision += 1
    record.judgement, record.source_arrival_id = state, arrival.id
    record.changed_by, record.changed_by_name = user.id, getattr(user, "full_name", None)
    record.changed_at = datetime.now()
    arrival.arrival_judgement = state


def ensure_arrival(db, row, user, *, reset_judgement=True):
    arrival = (db.query(WarehouseGoodsArrival).filter_by(id=row.arrival_fact_id)
               .with_for_update().one_or_none()) if row.arrival_fact_id else None
    if arrival:
        return arrival
    arrival = WarehouseGoodsArrival(origin_qc_item_id=row.id, package_id=row.package_id,
        order_sn=row.order_sn, item_id=row.item_id, sku=row.sku, product_name=row.product_name,
        assignment_status="confirmed" if row.order_sn and row.item_id is not None and row.sku else "unverified",
        received_quantity=None, created_at=datetime.now(), created_by=user.id,
        created_by_name=getattr(user, "full_name", None), revision=1, arrival_judgement="unknown")
    db.add(arrival)
    db.flush()
    row.arrival_fact_id = arrival.id
    if reset_judgement and available(db):
        set_judgement(db, arrival, "unknown", user)
    return arrival


def lock_facts(db, rows):
    """先锁完整事实集合，再锁判断键，子集并行更正不交错持锁。"""
    ids = sorted({r.arrival_fact_id for r in rows if r.arrival_fact_id})
    if ids:
        list(db.query(WarehouseGoodsArrival).filter(WarehouseGoodsArrival.id.in_(ids))
             .order_by(WarehouseGoodsArrival.id).with_for_update())
    if db.bind.dialect.name == "postgresql":
        for order, item in sorted({(r.order_sn, r.item_id) for r in rows
                                  if r.order_sn and r.item_id is not None}):
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                       {"key": f"warehouse-arrival-judgement:{order}:{item}"})


def _batch(db, unit, *, submitted=False):
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    if batch is None:
        batch = WarehouseQcQuantityBatch(unit_id=unit.id, kind="initial", rows_json=[],
            revision=0, created_at=datetime.now())
        
        if submitted:
            batch.submitted_at = unit.qc_at
        db.add(batch)
    return batch


def _begin(db, unit_id, value, operation):
    from . import quantity_batches as q, service
    _require(db)
    data = _data(value)
    q.lock_request(db, data["request_id"])
    saved = db.get(WarehouseQuantityOperation, str(data["request_id"]))
    if saved:
        if saved.unit_id != unit_id or saved.operation != operation or saved.payload_sha256 != q._hash(data):
            raise q.QuantityConflict("这个请求号已经用于不同的原记录操作，请先核对原结果")
        return data, saved, None, None
    if q._request(db, data["request_id"]) is not None:
        raise q.QuantityConflict("这个请求号已被其它操作使用，请核对原结果")
    identity = db.get(WarehouseQcUnit, unit_id)
    if identity is None:
        raise ValueError("原质检记录不存在")
    from . import procurement
    from purchase_warehouse.receiving.models import WarehousePackage
    packages = sorted({r.package_id for r in q._items(db, unit_id) if r.package_id})
    list(db.query(WarehousePackage).filter(WarehousePackage.id.in_(packages))
         .order_by(WarehousePackage.id).with_for_update())
    procurement.lock_round(db, identity.plan_sn, identity.target_sku)
    unit = service._lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("原质检记录不存在")
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    revision = batch.revision if batch else 0
    if data.get("expected_revision") != revision:
        raise q.QuantityConflict("原记录已被更新，请重新读取当前内容后再核对；输入尚未覆盖")
    return data, None, unit, batch


def _finish(db, unit, rows, batch, data, operation, user, before):
    from . import quantity_batches as q
    batch.revision = (batch.revision or 0) + 1
    db.flush()
    receipt = {"item_ids": [r.id for r in rows], "unit_id": unit.id}
    event = WarehouseQuantityOperation(request_id=str(data["request_id"]),
        payload_sha256=q._hash(data),
        operation=operation, unit_id=unit.id, before_json=before, after_json=snapshot(db, rows, batch),
        receipt_json=receipt, actor_id=user.id, actor_name=getattr(user, "full_name", None),
        created_at=datetime.now())
    db.add(event)
    db.flush()
    if operation in ("correct", "recover"):
        from purchase_warehouse.urgency.progress_service import safe_capture
        safe_capture(db, "qc", unit, correction_key=event.request_id)
    return operation_response(db, event, existing=False)


def operation_response(db, operation, *, existing=True):
    from . import quantity_batches as q, service
    item_ids = operation.receipt_json.get("item_ids", [])
    rows = (db.query(WarehouseQcItem).filter(WarehouseQcItem.id.in_(item_ids))
            .order_by(WarehouseQcItem.id).all()) if item_ids else []
    unit_ids = list(dict.fromkeys(r.unit_id for r in rows if r.unit_id))
    if not unit_ids and operation.unit_id:
        unit_ids = [operation.unit_id]
    unit = db.get(WarehouseQcUnit, unit_ids[0]) if unit_ids else None
    result = q._response(db, unit, existing=existing) if unit else {
        "unit_id": None, "items": [], "quantity_batch": None, "goods_progress": []}
    result.update(request_id=operation.request_id, unit_ids=unit_ids, existing=existing)
    if len(unit_ids) > 1:
        result["items"] = [service._item_brief(r) for r in rows]
    if operation.receipt_json.get("remaining_unit_id"):
        result["remaining_unit_id"] = operation.receipt_json["remaining_unit_id"]
    return result


def _selected(db, unit, data):
    from . import quantity_batches as q
    all_rows = q._items(db, unit.id)
    supplied = {r["qc_item_id"]: r for r in data.get("rows", [])}
    if len(supplied) != len(data.get("rows", [])) or not set(supplied).issubset({r.id for r in all_rows}):
        raise ValueError("现场记录不属于当前货品范围，请返回原记录核对")
    return all_rows, [r for r in all_rows if r.id in supplied], supplied


def judgement_entries(rows, supplied):
    """同PO明细只更新一次人工判断，相冲突的选择整笔拒绝。"""
    result = {rid: dict(entry) for rid, entry in supplied.items()}
    seen = {}
    for row in rows:
        entry = result.get(row.id, {})
        if entry.get("arrival_judgement") is None:
            continue
        key = (row.order_sn, row.item_id)
        chosen = (entry["arrival_judgement"], entry.get("judgement_revision"))
        if key in seen:
            if seen[key] != chosen:
                raise ValueError("同一采购货品的到货判断不一致，请核对后保留一个当前判断")
            entry.pop("arrival_judgement", None)
        else:
            seen[key] = chosen
    return result


def save(db, unit_id, request, user):
    from . import quantity_batches as q, service
    data, saved, unit, batch = _begin(db, unit_id, request, "save")
    if saved:
        return operation_response(db, saved)
    assert_active_work(db, unit.id, check_assignment=False)
    if batch and batch.submitted_at:
        raise ValueError("本批已经提交；补记数字或判断请用原记录补充／修改，原检查结论保留")
    if unit.status in ("待运营确认", "质检完成", "已终止"):
        raise ValueError("原批已结束或已送确认，请从原记录补充／修改，不重新保存为待检")
    all_rows, rows, supplied = _selected(db, unit, data)
    supplied = judgement_entries(rows, supplied)
    lock_facts(db, rows)
    before = snapshot(db, all_rows, batch)
    batch = batch or _batch(db, unit)
    batch.created_by, batch.created_by_name = user.id, getattr(user, "full_name", None)
    draft_state = dict(batch.draft_json or {})
    draft_rows = {r["qc_item_id"]: dict(r) for r in draft_state.get("rows", [])}
    reset_keys = set()
    dirty_keys = {(r.order_sn, r.item_id) for r in rows
                  if supplied[r.id].get("arrival_judgement") is not None}
    for row in sorted(rows, key=lambda r: (r.order_sn or "", r.item_id or 0, r.id)):
        entry = supplied[row.id]
        created = not row.arrival_fact_id
        arrival = ensure_arrival(db, row, user, reset_judgement=False)
        key = (row.order_sn, row.item_id)
        if created and key not in dirty_keys and key not in reset_keys:
            set_judgement(db, arrival, "unknown", user)
            reset_keys.add(key)
        _update_arrival(db, arrival, entry, user, correct=False)
        if "checked_quantity" in entry:
            draft_rows[row.id] = {"qc_item_id": row.id, "checked_quantity": entry["checked_quantity"]}
    draft_state["rows"] = list(draft_rows.values())
    if "checked_scope" in data:
        batch.checked_scope = data["checked_scope"]
    draft = data.get("draft")
    if draft is not None:
        from .schemas import QcSaveRequest
        validated = QcSaveRequest.model_validate(draft).model_dump(exclude_unset=True)
        service.save_unit_evidence(unit, validated)
        draft_state["spec"] = _safe(validated)
    batch.draft_json = draft_state
    return _finish(db, unit, rows or all_rows, batch, data, "save", user, before)


def _update_arrival(db, arrival, entry, user, *, correct):
    from .quantity_batches import QuantityConflict
    if entry.get("arrival_revision") is not None and entry["arrival_revision"] != arrival.revision:
        raise QuantityConflict("这次来货资料已经更新，请读取当前记录后再核对")
    if "received_quantity" in entry:
        number = entry["received_quantity"]
        if not correct and arrival.received_quantity is not None and number != arrival.received_quantity:
            raise QuantityConflict("本次实收已经记录；若原数填错，请用原记录补充／修改，避免覆盖别人记录")
        arrival.received_quantity = number
    if entry.get("arrival_judgement") is not None:
        if entry.get("judgement_revision") is None:
            raise QuantityConflict("请先读取这款货当前到货判断，再补充或更正")
        set_judgement(db, arrival, entry["arrival_judgement"], user,
                      expected_revision=entry["judgement_revision"])
    arrival.revision += 1


def correct(db, unit_id, request, user):
    from . import quantity_batches as q
    data, saved, unit, batch = _begin(db, unit_id, request, "correct")
    if saved:
        return operation_response(db, saved)
    all_rows, rows, supplied = _selected(db, unit, data)
    supplied = judgement_entries(rows, supplied)
    lock_facts(db, rows)
    before = snapshot(db, all_rows, batch)
    batch = batch or _batch(db, unit, submitted=unit.status in ("质检完成", "待运营确认", "运营驳回", "已终止"))
    facts = {f["qc_item_id"]: dict(f) for f in batch.rows_json}
    for row in sorted(rows, key=lambda r: (r.order_sn or "", r.item_id or 0, r.id)):
        arrival = ensure_arrival(db, row, user, reset_judgement=False)
        entry = supplied[row.id]
        _update_arrival(db, arrival, entry, user, correct=True)
        if "checked_quantity" in entry:
            if batch.submitted_at is None:
                raise ValueError("尚未提交检查结果；处理数量请随本次结果记录，不把补数字当作检查完成")
            fact = facts.setdefault(row.id, {"qc_item_id": row.id, "arrival_id": arrival.id,
                "checked_quantity": None, "partial": False})
            fact["checked_quantity"] = entry["checked_quantity"]
    batch.rows_json = list(facts.values())
    if data.get("checked_scope") is not None:
        batch.checked_scope = data["checked_scope"]
        for row in rows or all_rows:
            arrival = ensure_arrival(db, row, user, reset_judgement=False)
            arrival.remainder_state = data["checked_scope"]
            arrival.revision += 1
            if row.id in facts:
                facts[row.id]["partial"] = data["checked_scope"] == "remaining"
        batch.rows_json = list(facts.values())
    return _finish(db, unit, rows or all_rows, batch, data, "correct", user, before)


def recover(db, unit_id, request, user, *, confirmed_exception_event_id=None):
    from . import quantity_batches as q
    data, saved, unit, batch = _begin(db, unit_id, request, "recover")
    if saved:
        return operation_response(db, saved)
    all_rows = q._items(db, unit.id)
    ids = data.get("qc_item_ids")
    rows = all_rows if ids is None else [r for r in all_rows if r.id in ids]
    if not rows or (ids is not None and len({r.id for r in rows}) != len(ids)):
        raise ValueError("请选择原记录中的实际货品范围")
    lock_facts(db, rows)
    action = data["action"]
    if action == "restore_exception":
        from purchase_warehouse.exception_center.workflow import guard_original_goods_recovery
        guard_original_goods_recovery(db, unit, all_rows, confirmed_exception_event_id)
    before = snapshot(db, all_rows, batch)
    batch = batch or _batch(db, unit, submitted=unit.status in ("质检完成", "待运营确认"))
    if action == "finish_remaining" and unit.status not in ("质检完成", "待运营确认", "已终止") and batch.kind != "remaining":
        raise ValueError("本批尚未提交；请先如实选择本次处理范围，不把结束余货当作检查完成")
    if action == "mark_erp_handled":
        draft = dict(batch.draft_json or {})
        closed_ids = set(draft.get("erp_handled_item_ids", [])) | {r.id for r in rows}
        draft["erp_handled_item_ids"] = sorted(closed_ids)
        batch.draft_json = draft
        batch.work_closed = "erp_handled" if {r.id for r in all_rows}.issubset(closed_ids) else None
    elif action == "undo_erp_handled":
        draft = dict(batch.draft_json or {})
        closed_ids = set(draft.get("erp_handled_item_ids", []))
        if batch.work_closed == "erp_handled" and not closed_ids:
            closed_ids = {r.id for r in all_rows}
        if not closed_ids.intersection({r.id for r in rows}):
            raise ValueError("本记录没有需要撤销的领星已处理标记")
        draft["erp_handled_item_ids"] = sorted(closed_ids - {r.id for r in rows})
        batch.draft_json = draft
        batch.work_closed = None
    else:
        for row in rows:
            arrival = ensure_arrival(db, row, user, reset_judgement=False)
            if action == "restore_remaining":
                if arrival.remainder_disposition == "exception":
                    raise ValueError("这部分已转异常，请明确恢复原异常范围后继续")
                arrival.remainder_state = "remaining"
            elif action == "finish_remaining":
                arrival.remainder_state = "done"
            elif action == "void_arrival":
                arrival.is_void = True
            elif action == "restore_arrival":
                arrival.is_void = False
            elif action == "restore_exception":
                arrival.remainder_disposition = "available"
                arrival.remainder_state = "remaining"
                if arrival.disposition_unit_id is None and unit.status == "已终止":
                    arrival.disposition_unit_id = unit.id
            arrival.revision += 1
        _close_related_drafts(db, {r.arrival_fact_id for r in rows}, action)
    result = _finish(db, unit, rows, batch, data, "recover", user, before)
    if action in ("restore_remaining", "restore_exception"):
        target = ensure_remaining_task(db, unit, rows, user)
        if target:
            result["remaining_unit_id"] = target
            event = db.get(WarehouseQuantityOperation, str(data["request_id"]))
            event.receipt_json = {**event.receipt_json, "remaining_unit_id": target}
    return result


def ensure_remaining_task(db, unit, rows, user):
    """明确恢复才恢复作业入口；原提交/终止历史不改，不再登记实收。"""
    from . import quantity_batches as q
    from .quantity_schemas import QuantityContinueRequest
    if unit.status not in ("质检完成", "待运营确认", "已终止"):
        return unit.id
    ids = {r.arrival_fact_id for r in rows if r.arrival_fact_id}
    active = (db.query(WarehouseQcItem).join(WarehouseQcUnit,
        WarehouseQcUnit.id == WarehouseQcItem.unit_id).filter(
        WarehouseQcItem.arrival_fact_id.in_(ids),
        WarehouseQcUnit.status.notin_(("质检完成", "待运营确认", "已终止")),
        ~WarehouseQcUnit.id.in_(closed_work_unit_ids(db))).first())
    if active:
        return active.unit_id
    response = q.continue_batch(db, unit.id, QuantityContinueRequest(
        request_id=uuid4(), kind="remaining", source_item_ids=[r.id for r in rows]), user)
    return response["unit_id"]


def _close_related_drafts(db, arrival_ids, action):
    unit_ids = {u for u, in db.query(WarehouseQcItem.unit_id).filter(
        WarehouseQcItem.arrival_fact_id.in_(arrival_ids))}
    for batch in db.query(WarehouseQcQuantityBatch).filter(WarehouseQcQuantityBatch.unit_id.in_(unit_ids)):
        rows = db.query(WarehouseQcItem).filter_by(unit_id=batch.unit_id).all()
        arrivals = [db.get(WarehouseGoodsArrival, r.arrival_fact_id) for r in rows if r.arrival_fact_id]
        if action == "void_arrival" and arrivals and len(arrivals) == len(rows) and all(a.is_void for a in arrivals):
            batch.work_closed = "void_arrival"
        elif action == "restore_arrival" and batch.work_closed == "void_arrival":
            batch.work_closed = None
        elif action == "finish_remaining" and batch.kind == "remaining" and not batch.submitted_at:
            if all(r.arrival_fact_id in arrival_ids for r in rows):
                batch.work_closed = "remaining_finished"
        elif action == "restore_remaining" and batch.work_closed == "remaining_finished":
            batch.work_closed = None


def mark_exception_disposition(db, rows, unit_id, user):
    if not available(db):
        return
    lock_facts(db, rows)
    before = snapshot(db, rows)
    for row in rows:
        created = not row.arrival_fact_id
        arrival = ensure_arrival(db, row, user, reset_judgement=False)
        if created and row.quantity_actual is not None:
            arrival.received_quantity = row.quantity_actual
        arrival.remainder_disposition = "exception"
        arrival.disposition_unit_id = unit_id
        arrival.revision += 1
    db.flush()
    db.add(WarehouseQuantityOperation(request_id=str(uuid4()), payload_sha256="0" * 64,
        operation="exception_end", unit_id=unit_id, before_json=before, after_json=snapshot(db, rows),
        receipt_json={"item_ids": [r.id for r in rows]}, actor_id=user.id,
        actor_name=getattr(user, "full_name", None), created_at=datetime.now()))


def reconcile_package_assignment(db, package, source_rows, user, review_required, request_id, mappings=None):
    """更正归属不新建实收。待核数字仍留原实物，不归给旧PO。"""
    if not available(db):
        raise ValueError("采购归属补救尚未完成数据库升级，原记录未改变")
    rows = db.query(WarehouseQcItem).filter_by(package_id=package.id).all()
    lock_facts(db, rows)
    before = snapshot(db, rows)
    desired = {(r.get("order_sn"), r.get("item_id")): r for r in source_rows}
    explicit = {old.id: fresh for old, fresh in (mappings or [])}
    if not explicit and len(rows) == len(source_rows) == 1:
        explicit[rows[0].id] = source_rows[0]
    seen = set()
    for row in rows:
        if not row.arrival_fact_id:
            continue
        if row.arrival_fact_id in seen:
            continue
        seen.add(row.arrival_fact_id)
        arrival = db.query(WarehouseGoodsArrival).filter_by(id=row.arrival_fact_id).with_for_update().one()
        original = {"order_sn": arrival.order_sn, "item_id": arrival.item_id,
            "sku": arrival.sku, "received_quantity": arrival.received_quantity,
            "arrival_judgement": arrival.arrival_judgement}
        chosen = explicit.get(row.id, desired.get((row.order_sn, row.item_id)))
        arrival.assignment_json = {"previous": original, "review_required": bool(review_required),
                                   "proposed": _safe(chosen)}
        if chosen and not review_required:
            compatible = chosen.get("sku") == arrival.sku
            arrival.order_sn, arrival.item_id, arrival.sku = chosen["order_sn"], chosen["item_id"], chosen["sku"]
            arrival.product_name = chosen.get("product_name")
            arrival.assignment_status = "confirmed"
            if not compatible:
                arrival.received_quantity = None
            set_judgement(db, arrival, "unknown", user)
        else:
            arrival.assignment_status = "unverified"
            arrival.order_sn, arrival.item_id = None, None
        arrival.revision += 1
    db.flush()
    rid = str(uuid4())  
    db.add(WarehouseQuantityOperation(request_id=rid, payload_sha256="0" * 64,
        operation="assignment", package_id=package.id, before_json=before,
        after_json={**snapshot(db, rows), "purchase_request_id": str(request_id)},
        receipt_json={"item_ids": [r.id for r in rows]}, actor_id=user.id,
        actor_name=getattr(user, "full_name", None), created_at=datetime.now()))
    return {"affected_arrival_ids": [r.arrival_fact_id for r in rows if r.arrival_fact_id]}


def closed_work_unit_ids(db):
    """首页各窗口共用同一批量谓词；不改作业质量终态或库存。"""
    from . import quantity_batches as q
    from purchase_warehouse.receiving.models import WarehousePackage
    cancelled = select(WarehouseQcItem.unit_id).join(WarehousePackage,
        WarehousePackage.id == WarehouseQcItem.package_id).where(
        WarehouseQcItem.unit_id.isnot(None)).group_by(WarehouseQcItem.unit_id).having(
            func.sum(case((WarehousePackage.registration_cancelled_at.is_(None), 1), else_=0)) == 0)
    if not q.available(db):
        return cancelled
    closed_ids = row_closed_ids(db)
    closed = (select(WarehouseQcItem.unit_id).outerjoin(WarehouseGoodsArrival,
        WarehouseGoodsArrival.id == WarehouseQcItem.arrival_fact_id)
        .outerjoin(WarehousePackage, WarehousePackage.id == WarehouseQcItem.package_id)
        .where(WarehouseQcItem.unit_id.isnot(None)).group_by(WarehouseQcItem.unit_id)
        .having(func.sum(case((or_(WarehouseQcItem.id.in_(closed_ids),
            WarehouseGoodsArrival.is_void.is_(True),
            WarehousePackage.registration_cancelled_at.isnot(None)), 0), else_=1)) == 0))
    return closed


def row_closed_ids(db):
    """批量取人工收尾范围，部分收尾不吞掉同单元其它货。"""
    batches = db.query(WarehouseQcQuantityBatch).all()
    entire = {b.unit_id for b in batches if b.work_closed}
    ids = {rid for b in batches for rid in (b.draft_json or {}).get("erp_handled_item_ids", [])}
    if entire:
        ids.update(rid for rid, in db.query(WarehouseQcItem.id).filter(WarehouseQcItem.unit_id.in_(entire)))
    return ids


def remaining_work(db):
    """已提交的剩余实物只投影一次；有进行中续批时由原任务承接。"""
    if not available(db):
        return []
    rows = (db.query(WarehouseQcItem, WarehouseQcUnit, WarehouseGoodsArrival)
        .join(WarehouseQcUnit, WarehouseQcUnit.id == WarehouseQcItem.unit_id)
        .join(WarehouseGoodsArrival, WarehouseGoodsArrival.id == WarehouseQcItem.arrival_fact_id)
        .filter(WarehouseGoodsArrival.remainder_state == "remaining",
                WarehouseGoodsArrival.remainder_disposition == "available",
                WarehouseGoodsArrival.is_void.is_(False),
                ~WarehouseQcUnit.id.in_(closed_work_unit_ids(db)))
        .order_by(WarehouseQcUnit.id.desc()).all())
    active = {a.id for _, u, a in rows if u.status not in ("质检完成", "待运营确认", "已终止")}
    seen, output = set(), {}
    for _, unit, arrival in rows:
        if arrival.id in seen or arrival.id in active or unit.status == "已终止":
            continue
        seen.add(arrival.id)
        item = output.setdefault(unit.id, {"unit_id": unit.id, "target_sku": unit.target_sku,
            "product_name": unit.target_product_name, "kind": unit.kind, "status": unit.status,
            "task_label": "原余货待继续", "arrival_ids": []})
        item["arrival_ids"].append(arrival.id)
    return list(output.values())


def closed_work_package_ids(db):
    """该箱有作业且所有对应事项都已人工收尾，才从待取入口移除。"""
    closed = closed_work_unit_ids(db)
    return (select(WarehouseQcItem.package_id).where(WarehouseQcItem.package_id.isnot(None))
        .group_by(WarehouseQcItem.package_id).having(func.sum(case((or_(
            WarehouseQcItem.unit_id.is_(None), ~WarehouseQcItem.unit_id.in_(closed)), 1), else_=0)) == 0))


def work_finished(db, unit_id):
    """人工收尾的待检状态也是固定历史，新实物不可再并进原任务。"""
    return bool(db.query(WarehouseQcUnit.id).filter(WarehouseQcUnit.id == unit_id,
                WarehouseQcUnit.id.in_(closed_work_unit_ids(db))).first())


def procurement_review(db, unit_id):
    from sqlalchemy.exc import DBAPIError
    from . import procurement
    try:
        with db.begin_nested():
            return procurement.pending_review(db, unit_id)
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return None
        raise


def assert_active_work(db, unit_id, *, check_assignment=True):
    from sqlalchemy.exc import DBAPIError
    from . import quantity_batches as q
    try:
        with db.begin_nested():
            blocked = db.query(WarehouseQcUnit.id).filter(
                WarehouseQcUnit.id == unit_id,
                WarehouseQcUnit.id.in_(closed_work_unit_ids(db))).first()
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            blocked = None
        else:
            raise
    if blocked:
        raise q.QuantityConflict("这条网站事项已收尾或登记已撤销；请从原记录明确恢复，不重复推进业务")
    if check_assignment and procurement_review(db, unit_id):
        raise q.QuantityConflict("原采购归属已更正或待核实，历史结果保留；请先核对本次实际货品再继续")
