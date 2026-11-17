"""未知采购的实物先记录；明确关联时沿用原事实，不再登记一次来货。"""
from datetime import datetime

from sqlalchemy import func

from . import quantity_batches as q, quantity_operations as ops
from .models import WarehouseQcItem, WarehouseQcUnit
from .quantity_models import WarehouseGoodsArrival, WarehouseQuantityOperation, WarehouseQcQuantityBatch
from purchase_warehouse.receiving.models import WarehousePackage


def context(db, package_id):
    if db.get(WarehousePackage, package_id) is None:
        raise ValueError("原收货记录不存在")
    if not ops.available(db):
        return {"package_id": package_id, "goods_facts": [], "available": False}
    arrivals = db.query(WarehouseGoodsArrival).filter_by(package_id=package_id).order_by(WarehouseGoodsArrival.id).all()
    return {"package_id": package_id, "available": True,
        "assignment_candidates": assignment_candidates(db, package_id), "goods_facts": [
        {"arrival_id": a.id, "arrival_revision": a.revision, "product_name": a.product_name,
         "unit_label": (a.assignment_json or {}).get("unit_label") or "实物计数单位",
         "received_quantity": a.received_quantity,
         "raw_received_quantity": (a.assignment_json or {}).get("raw_received_quantity"),
         "assignment_status": a.assignment_status, "qc_item_id": a.origin_qc_item_id,
         "superseded_by_arrival_id": (a.assignment_json or {}).get("superseded_by_arrival_id"),
         "order_sn": a.order_sn, "item_id": a.item_id, "sku": a.sku, "voided": a.is_void}
        for a in arrivals]}


def assignment_candidates(db, package_id):
    """服务端统一判定可挂原实物的空作业，不要求员工猜操作先后。"""
    rows = db.query(WarehouseQcItem).filter_by(package_id=package_id).order_by(WarehouseQcItem.id).all()
    unit_ids = {r.unit_id for r in rows if r.unit_id}
    units = {u.id: u for u in db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(unit_ids))}
    batches = {b.unit_id: b for b in db.query(WarehouseQcQuantityBatch).filter(WarehouseQcQuantityBatch.unit_id.in_(unit_ids))}
    arrival_ids = {r.arrival_fact_id for r in rows if r.arrival_fact_id}
    arrivals = {a.id: a for a in db.query(WarehouseGoodsArrival).filter(WarehouseGoodsArrival.id.in_(arrival_ids))}
    history = q._arrival_history(db, arrival_ids)
    counts = dict(db.query(WarehouseQcItem.arrival_fact_id, func.count(WarehouseQcItem.id))
        .filter(WarehouseQcItem.arrival_fact_id.in_(arrival_ids)).group_by(WarehouseQcItem.arrival_fact_id))
    result = []
    for row in rows:
        unit, batch, old = units.get(row.unit_id), batches.get(row.unit_id), arrivals.get(row.arrival_fact_id)
        reason = None
        if not row.order_sn or row.item_id is None or not row.sku or unit is None:
            reason = "请先确认这箱实际采购商品"
        elif (row.qc_at or row.exception_id or row.quantity_actual is not None
              or row.status not in ("待检", "待质检", "质检中")
              or unit.status not in ("待质检", "质检中") or unit.qc_at or unit.board_no or unit.board_loaded_at
              or batch and batch.submitted_at):
            reason = "已有检查结果、异常或交付，请保留原结果，从原记录核对实物归属"
        elif batch and (batch.work_closed not in (None, "void_arrival")
                or row.id in (batch.draft_json or {}).get("erp_handled_item_ids", [])):
            reason = "当前环节已经收尾，请先核对原记录，不自动合并实物"
        elif row.arrival_fact_id and (not old or old.origin_qc_item_id not in (None, row.id)
                or old.received_quantity is not None
                or (old.assignment_json or {}).get("raw_received_quantity") is not None
                or history.get(old.id) or counts.get(old.id, 0) > 1):
            reason = "这条作业已有实收数或已提交历史，请从原记录核对，不能自动合并两笔来货"
        result.append({"qc_item_id": row.id, "unit_id": row.unit_id, "order_sn": row.order_sn,
            "item_id": row.item_id, "sku": row.sku, "product_name": row.product_name,
            "status": row.status, "can_assign_goods_fact": reason is None,
            "assignment_blocked_reason": reason})
    return result


def _begin(db, package_id, request, operation):
    ops._require(db)
    data = ops._data(request)
    q.lock_request(db, data["request_id"])
    event = db.get(WarehouseQuantityOperation, str(data["request_id"]))
    if event:
        if event.package_id != package_id or event.operation != operation or event.payload_sha256 != q._hash(data):
            raise q.QuantityConflict("这个请求号已用于不同的实物记录，请先核对原结果")
        return data, event, None
    if q._request(db, data["request_id"]) is not None:
        raise q.QuantityConflict("这个请求号已被其它操作使用")
    package = db.query(WarehousePackage).filter_by(id=package_id).with_for_update().one_or_none()
    if package is None:
        raise ValueError("原收货记录不存在")
    if package.registration_cancelled_at:
        raise ValueError("这条收货登记已撤销，请先从原记录恢复")
    return data, None, package


def _finish(db, package_id, data, operation, user, before, ids):
    db.flush()
    event = WarehouseQuantityOperation(request_id=str(data["request_id"]),
        payload_sha256=q._hash(data), operation=operation, package_id=package_id,
        before_json=before, after_json=context(db, package_id), receipt_json={"arrival_ids": ids},
        actor_id=user.id, actor_name=getattr(user, "full_name", None), created_at=datetime.now())
    db.add(event)
    db.flush()
    return {**context(db, package_id), "request_id": event.request_id, "existing": False}


def request_status(db, package_id, request_id):
    ops._require(db)
    event = db.get(WarehouseQuantityOperation, str(request_id))
    if event is None:
        return {"found": False, "request_id": str(request_id)}
    if event.package_id != package_id or event.operation not in ("package_save", "package_assign"):
        raise q.QuantityConflict("请求回执不属于这条实物记录")
    return {"found": True, "result": {**context(db, package_id), "request_id": event.request_id, "existing": True}}


def save(db, package_id, request, user):
    data, event, package = _begin(db, package_id, request, "package_save")
    if event:
        return request_status(db, package_id, data["request_id"])["result"]
    before = context(db, package_id)
    ids, seen = [], set()
    for row in data["rows"]:
        aid = row.get("arrival_id")
        if aid:
            if aid in seen:
                raise ValueError("同一实物记录不能在一次保存中重复出现")
            seen.add(aid)
            arrival = db.query(WarehouseGoodsArrival).filter_by(id=aid, package_id=package_id).with_for_update().one_or_none()
            if not arrival or arrival.origin_qc_item_id is not None:
                raise ValueError("请选择这箱尚未关联采购的原实物记录；已关联的数字请从质检原记录更正")
            if row.get("arrival_revision") != arrival.revision:
                raise q.QuantityConflict("实物记录已被更新，请重新读取原记录后再核对")
            if (arrival.assignment_json or {}).get("superseded_by_arrival_id"):
                raise ValueError("这条空占位已由原实物记录承接，只保留审计，不作为另一笔来货恢复")
        else:
            arrival = WarehouseGoodsArrival(package_id=package_id, assignment_status="unverified",
                received_quantity=None, created_at=datetime.now(), created_by=user.id,
                created_by_name=getattr(user, "full_name", None), revision=0)
            db.add(arrival)
        if "product_name" in row:
            arrival.product_name = row["product_name"]
        if "received_quantity" in row:
            arrival.received_quantity = row["received_quantity"]
        if row.get("is_void") is not None:
            if not aid:
                raise ValueError("请从已有实物记录撤销或恢复，不新建一笔撤销记录")
            arrival.is_void = row["is_void"]
        metadata = dict(arrival.assignment_json or {})
        if "unit_label" in row:
            metadata["unit_label"] = row["unit_label"]
        arrival.assignment_json = metadata
        arrival.revision += 1
        db.flush()
        ids.append(arrival.id)
    return _finish(db, package.id, data, "package_save", user, before, ids)


def assign(db, package_id, arrival_id, request, user):
    
    data = ops._data(request)
    data["arrival_id"] = arrival_id
    data, event, package = _begin(db, package_id, data, "package_assign")
    if event:
        return request_status(db, package_id, data["request_id"])["result"]
    identity = db.get(WarehouseQcItem, data["qc_item_id"])
    if identity and identity.unit_id:
        from . import service
        service._lock_unit(db, identity.unit_id)
    row = db.query(WarehouseQcItem).filter_by(id=data["qc_item_id"], package_id=package_id).with_for_update().populate_existing().one_or_none()
    ids = {arrival_id} | ({row.arrival_fact_id} if row and row.arrival_fact_id else set())
    locked = {a.id: a for a in db.query(WarehouseGoodsArrival).filter(
        WarehouseGoodsArrival.package_id == package_id, WarehouseGoodsArrival.id.in_(ids))
        .order_by(WarehouseGoodsArrival.id).with_for_update().populate_existing()}
    arrival = locked.get(arrival_id)
    if (not arrival or arrival.origin_qc_item_id is not None or arrival.is_void
            or (arrival.assignment_json or {}).get("superseded_by_arrival_id")):
        raise ValueError("请选择尚未关联、没有撤销的原实物记录")
    if arrival.revision != data["arrival_revision"]:
        raise q.QuantityConflict("这笔实物记录已更新，请重新核对")
    if not row:
        raise ValueError("请先确认这箱实际采购商品，再选择尚未记录实收的对应货品")
    candidate = next(c for c in assignment_candidates(db, package_id) if c["qc_item_id"] == row.id)
    if not candidate["can_assign_goods_fact"]:
        raise ValueError(candidate["assignment_blocked_reason"])
    before = context(db, package_id)
    placeholder = locked.get(row.arrival_fact_id)
    if placeholder:
        placeholder.origin_qc_item_id = None
        placeholder.is_void, placeholder.assignment_status = True, "superseded"
        placeholder.assignment_json = {**(placeholder.assignment_json or {}),
            "superseded_by_arrival_id": arrival.id, "original_qc_item_id": row.id}
        placeholder.revision += 1
        
        db.flush()
    metadata = dict(arrival.assignment_json or {})
    metadata["raw_received_quantity"] = arrival.received_quantity
    metadata["purchase_unit_confirmed"] = data.get("confirm_purchase_unit", False)
    if not data.get("confirm_purchase_unit", False):
        arrival.received_quantity = None
    arrival.assignment_json = metadata
    arrival.origin_qc_item_id, row.arrival_fact_id = row.id, arrival.id
    arrival.order_sn, arrival.item_id, arrival.sku = row.order_sn, row.item_id, row.sku
    arrival.assignment_status = "confirmed"
    arrival.product_name = row.product_name or arrival.product_name
    arrival.revision += 1
    if placeholder:
        from .quantity_models import WarehousePurchaseArrivalJudgement
        ops.lock_facts(db, [row])
        current = db.query(WarehousePurchaseArrivalJudgement).filter_by(
            order_sn=row.order_sn, item_id=row.item_id).with_for_update().one_or_none()
        arrival.arrival_judgement = placeholder.arrival_judgement
        if current and current.source_arrival_id == placeholder.id:
            current.source_arrival_id = arrival.id
            current.revision += 1
            current.changed_at = datetime.now()
            current.changed_by, current.changed_by_name = user.id, getattr(user, "full_name", None)
        batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=row.unit_id).one_or_none()
        if batch:
            batch.rows_json = [{**fact, "arrival_id": arrival.id} if fact.get("qc_item_id") == row.id
                               else dict(fact) for fact in batch.rows_json]
            if batch.work_closed == "void_arrival":
                batch.work_closed = None
            batch.revision += 1
    else:
        ops.set_judgement(db, arrival, "unknown", user)
    return _finish(db, package.id, data, "package_assign", user, before, [arrival.id])
