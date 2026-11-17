"""Continue real replenishment through existing QC. No receiving or ERP side effects."""
from datetime import datetime
from hashlib import sha256
import json

from sqlalchemy import func, or_, text
from sqlalchemy.exc import DBAPIError

from .models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
from .quantity_models import WarehouseGoodsArrival as Arrival
from .resupply_models import (WarehouseResupplyGoods as Goods,
    WarehouseResupplyMaterial as Material, WarehouseResupplyWorkEvent as Event)
from purchase_warehouse.exception_center.models import (WarehouseException as ExceptionRow,
    WarehouseExceptionResolution as Resolution, WarehouseResupplyShipment as Shipment)


class ResupplyConflict(ValueError):
    pass


def _name(user):
    return user.full_name or user.username


def _optional(db, operation, fallback):
    try:
        with db.begin_nested():
            return operation()
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return fallback
        raise


def _require(db):
    if not explicit_work_enabled(db):
        raise ResupplyConflict("补发接续尚未完成数据库升级，本次内容未保存；原质检记录保留")


def explicit_work_enabled(db):
    return _optional(db, lambda: db.query(Event.id).limit(0).all(), None) is not None


def _lock(db, key):
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "warehouse-resupply:" + key})


def _revision(db, subject):
    return db.query(func.max(Event.revision)).filter_by(subject=subject).scalar() or 0


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _decision(exc, res):
    
    return _digest({"sku": exc.sku, "po": exc.order_sn, "item": exc.item_id,
        "quantity": res.quantity, "resupply": res.resupply_decision,
        "return": res.return_decision, "disposition": res.goods_disposition})


def _start(db, subject, req, user):
    _require(db)
    _lock(db, "request:" + str(req.request_id))
    value = {"subject": subject, **req.model_dump(mode="json")}
    digest = _digest(value)
    event = db.query(Event).filter_by(request_id=str(req.request_id)).one_or_none()
    if event:
        if event.subject != subject or event.actor_id != user.id or event.payload_sha256 != digest:
            raise ResupplyConflict("此操作凭据已用于其他内容或账号，请核对原操作")
        return digest, {**event.receipt_json, "existing": True}
    return digest, None


def _record(db, subject, req, user, digest, before, after, **result):
    revision = _revision(db, subject) + 1
    receipt = {"ok": True, "existing": False, "request_id": str(req.request_id),
               "revision": revision, **result}
    event = Event(subject=subject, request_id=str(req.request_id), payload_sha256=digest,
        action=req.action, revision=revision, before_json=before, after_json=after,
        receipt_json=receipt, actor_id=user.id, actor_name=_name(user), recorded_at=datetime.now())
    db.add(event)
    db.flush()
    return receipt


def request_status(db, subject, request_id, user):
    _require(db)
    _lock(db, "request:" + str(request_id))
    event = db.query(Event).filter_by(request_id=str(request_id), subject=subject,
                                     actor_id=user.id).one_or_none()
    return {"found": event is not None, "receipt": event.receipt_json if event else None}


def _history(db, subject):
    events = db.query(Event).filter_by(subject=subject).order_by(Event.id.desc()).limit(201).all()
    return [{"id": e.id, "action": e.action, "revision": e.revision, "actor": e.actor_name,
        "at": e.recorded_at.isoformat(), "before": e.before_json, "after": e.after_json}
        for e in reversed(events[:200])], len(events) > 200


def _item(db, item):
    unit = db.get(Unit, item.unit_id) if item.unit_id else None
    return {"qc_item_id": item.id, "unit_id": item.unit_id, "sku": item.sku,
        "order_sn": item.order_sn, "item_id": item.item_id, "package_id": item.package_id,
        "logistics_no": item.logistics_no, "status": unit.status if unit else item.status,
        "inspection_round": unit.inspection_round if unit else None,
        "can_continue": bool(unit and unit.status in ("待质检", "质检中", "运营驳回")),
        "action_label": "继续质检" if unit and unit.qc_started_at else "开始本批质检"}


def _goods(db, link):
    arrival = db.get(Arrival, link.arrival_id)
    items = db.query(Item).filter_by(arrival_fact_id=link.arrival_id).order_by(Item.id).all()
    if not items:
        original = db.get(Item, link.qc_item_id)
        items = [original] if original else []
    mismatch = not arrival or arrival.is_void or arrival.assignment_status != "confirmed" or any(
        getattr(arrival, k) != link.snapshot_json.get(k) for k in ("order_sn", "item_id", "sku"))
    from purchase_warehouse.receiving.models import WarehousePackage
    from .quantity_operations import procurement_review
    for item in items:
        package = db.get(WarehousePackage, item.package_id)
        if (not package or package.registration_cancelled_at or (item.unit_id
                and (execution_hold(db, item.unit_id) or procurement_review(db, item.unit_id)))):
            mismatch = True
    return {"id": link.id, "shipment_id": link.shipment_id, "arrival_id": link.arrival_id,
        "cancelled": link.cancelled, "needs_review": mismatch,
        "received_quantity": arrival.received_quantity if arrival else None,
        "remainder_state": arrival.remainder_state if arrival else None,
        "snapshot": link.snapshot_json, "items": [_item(db, i) for i in items],
        "actor": link.created_by_name, "at": link.created_at.isoformat()}


def context(db, rid, user, package_id=None):
    _require(db)
    res = db.get(Resolution, rid)
    exc = db.get(ExceptionRow, res.exception_id) if res else None
    if not exc:
        raise LookupError("原补发处理意见不存在")
    links = db.query(Goods).filter_by(resolution_id=rid).order_by(Goods.id).all()
    linked = [_goods(db, link) for link in links]
    candidates = []
    if package_id:
        candidates = [_item(db, row) for row in db.query(Item).filter_by(package_id=package_id)
            .order_by(Item.id) if row.order_sn == exc.order_sn and row.sku == exc.sku
            and (exc.item_id is None or row.item_id == exc.item_id)]
    history, cut = _history(db, "resolution:" + str(rid))
    return {"resolution_id": rid, "exception_id": exc.id, "order_sn": exc.order_sn,
        "sku": exc.sku, "product_name": exc.product_name, "quantity": res.quantity,
        "exception_status": exc.status, "resupply_decision": res.resupply_decision,
        "completed": bool(res.resupply_done), "revision": _revision(db, "resolution:" + str(rid)),
        "decision_token": _decision(exc, res), "links": linked, "candidates": candidates,
        "shipments": [{"id": s.id, "tracking_no": s.tracking_no, "cancelled": s.cancelled}
            for s in db.query(Shipment).filter_by(resolution_id=rid).order_by(Shipment.id)],
        "history": history, "truncated": cut,
        "note": "数量可以不填。关联和本批通过不代表整条补发已办完；原异常不会自动关闭。"}


def unit_links(db, uid):
    def read():
        arrivals = [a for a, in db.query(Item.arrival_fact_id).filter_by(unit_id=uid) if a]
        records = [{"resolution_id": res.id, "exception_id": res.exception_id}
            for res in db.query(Resolution).join(Goods, Goods.resolution_id == Resolution.id)
            .filter(Goods.arrival_id.in_(arrivals), Goods.cancelled.is_(False)).distinct()]
        from purchase_warehouse.receiving.models import WarehousePackage
        legacy = db.query(Resolution).join(WarehousePackage, WarehousePackage.resolution_id == Resolution.id).join(
            Item, Item.package_id == WarehousePackage.id).filter(Item.unit_id == uid,
            WarehousePackage.is_resupply.is_(True)).distinct()
        known = {r["resolution_id"] for r in records}
        records.extend({"resolution_id": r.id, "exception_id": r.exception_id, "legacy_reference": True}
                       for r in legacy if r.id not in known)
        return records
    return _optional(db, read, [])


def package_links(db, pid):
    def read():
        return [{"resolution_id": rid, "exception_id": eid, "sku": sku}
            for rid, eid, sku in db.query(Resolution.id, Resolution.exception_id, Item.sku)
            .join(Goods, Goods.resolution_id == Resolution.id)
            .join(Item, Item.arrival_fact_id == Goods.arrival_id)
            .filter(Item.package_id == pid, Goods.cancelled.is_(False)).distinct()]
    return _optional(db, read, [])


def act(db, rid, req, user):
    subject = "resolution:" + str(rid)
    digest, replay = _start(db, subject, req, user)
    if replay:
        return replay
    
    row = None
    if req.action == "link":
        from . import procurement, service, quantity_operations
        from purchase_warehouse.receiving.models import WarehousePackage
        row = db.get(Item, req.qc_item_id)
        unit = db.get(Unit, row.unit_id) if row else None
        if not unit:
            raise LookupError("本批货品不存在，请先在原箱核对采购明细")
        package = db.query(WarehousePackage).filter_by(id=row.package_id).with_for_update().one_or_none()
        if not package or package.registration_cancelled_at:
            raise ResupplyConflict("本箱登记已撤销或不存在，请从原箱核实恢复后再操作")
        procurement.lock_round(db, unit.plan_sn, unit.target_sku)
        service._lock_unit(db, unit.id)
        db.refresh(row)
        quantity_operations.ensure_arrival(db, row, user, reset_judgement=False)
        quantity_operations.lock_facts(db, [row])
    from purchase_warehouse.exception_center.handoffs import lock_resolution
    exc, res, _ = lock_resolution(db, rid)
    if req.expected_revision != _revision(db, subject) or req.decision_token != _decision(exc, res):
        raise ResupplyConflict("补发事项或采购意见已变化，请保留输入并重新核对")
    if req.action == "link":
        if row.order_sn != exc.order_sn or row.sku != exc.sku or (exc.item_id is not None and row.item_id != exc.item_id):
            raise ResupplyConflict("本批采购货品与原异常不一致，请先在原箱核对采购归属")
        arrival = db.get(Arrival, row.arrival_fact_id)
        if arrival.is_void or arrival.assignment_status != "confirmed":
            raise ResupplyConflict("本批实物或采购归属待核对，请先保留事实并从原记录更正")
        shipment = db.get(Shipment, req.shipment_id) if req.shipment_id else None
        if req.shipment_id and (not shipment or shipment.resolution_id != rid):
            raise ResupplyConflict("所选物流票不属于这条补发意见")
        existing = db.query(Goods).filter_by(active_key="arrival:" + str(arrival.id)).one_or_none()
        if existing:
            raise ResupplyConflict("这批实物已有补发归属；请使用原关联，关联有误时先撤销更正")
        link = Goods(resolution_id=rid, shipment_id=req.shipment_id, arrival_id=arrival.id,
            qc_item_id=row.id, active_key="arrival:" + str(arrival.id), cancelled=False,
            snapshot_json={k: getattr(row, k) for k in ("package_id", "order_sn", "item_id", "sku", "logistics_no")},
            created_by=user.id, created_by_name=_name(user), created_at=datetime.now())
        db.add(link)
        db.flush()
        after = {"link_id": link.id, "arrival_id": arrival.id, "shipment_id": req.shipment_id,
                 "unit_id": row.unit_id, "historical": exc.status == "已关闭"}
        return _record(db, subject, req, user, digest, None, after, **after)
    if req.action == "unlink":
        link = db.query(Goods).filter_by(id=req.link_id, resolution_id=rid).with_for_update().one_or_none()
        if not link or link.cancelled:
            raise ResupplyConflict("原关联已撤销或不存在，请刷新核对")
        link.cancelled, link.active_key = True, None
        return _record(db, subject, req, user, digest, {"link_id": link.id, "cancelled": False},
                       {"link_id": link.id, "cancelled": True, "quality_history_preserved": True})
    if req.action == "finish":
        links = [_goods(db, x) for x in db.query(Goods).filter_by(resolution_id=rid, cancelled=False)]
        items = [i for x in links for i in x["items"]]
        if not res.resupply_decision or not links or any(x["needs_review"] for x in links):
            raise ResupplyConflict("请先核对本条补发实物的归属；不能用物流资料代替实际处理")
        if not items or any(i["status"] != "质检完成" for i in items):
            raise ResupplyConflict("本条已关联实物仍有未通过质检的批次，请先完成或更正原关联")
        if any(x["remainder_state"] != "done" for x in links):
            raise ResupplyConflict("已关联来货还有未检余货或范围未确认，请先从原质检记录处理")
    before = {"completed": bool(res.resupply_done)}
    res.resupply_done = req.action == "finish"
    from purchase_warehouse.exception_center.service import sync_resolution_status
    sync_resolution_status(res)
    return _record(db, subject, req, user, digest, before,
                   {"completed": res.resupply_done, "exception_status_preserved": exc.status},
                   completed=res.resupply_done)


def _materials(db, unit_ids):
    if not unit_ids:
        return []
    return _optional(db, lambda: db.query(Material).filter(Material.unit_id.in_(unit_ids))
                     .order_by(Material.id).populate_existing().all(), [])


def _source_valid(db, material):
    if material.needs_review:
        return False
    if material.mode == "lingxing_stock":
        return True  
    row = db.query(Item).filter_by(id=material.source_item_id).populate_existing().one_or_none()
    unit = db.query(Unit).filter_by(id=row.unit_id).populate_existing().one_or_none() if row else None
    if not row or not unit or row.sku != material.sku:
        return False
    if row.status != "质检完成" and not (row.precheck_at and not row.exception_id):
        return False
    if unit.status in ("已终止", "挂起", "运营驳回", "待运营确认"):
        return False
    if row.arrival_fact_id:
        arrival = db.get(Arrival, row.arrival_fact_id)
        if (not arrival or arrival.is_void or arrival.assignment_status != "confirmed"
                or arrival.remainder_disposition == "exception"):
            return False
    from .quantity_operations import procurement_review
    return not procurement_review(db, unit.id) and all(
        getattr(row, key) == material.snapshot_json.get(key) for key in ("order_sn", "item_id"))


def effective_children(db, unit):
    """QC-only source projection. Original ERP recipe and original results stay intact."""
    return effective_children_for_units(db, [unit])[unit.id]


def effective_children_for_units(db, units):
    grouped = {}
    for material in _materials(db, [u.id for u in units]):
        if not material.cancelled:
            grouped.setdefault(material.unit_id, {})[material.sku] = material
    return {u.id: _project_children(db, u, grouped.get(u.id, {})) for u in units}


def _project_children(db, unit, sources):
    children = [dict(c) for c in unit.combo_children_json or []]
    for child in children:
        material = sources.get(child.get("sku"))
        if material and _source_valid(db, material):
            child["qualified_source"] = {"id": material.id, "mode": material.mode,
                "quantity": material.quantity, "source_item_id": material.source_item_id,
                "order_sn": material.snapshot_json.get("order_sn"),
                "confirmed_by": material.created_by_name, "confirmed_at": material.created_at.isoformat(),
                "human_confirmed": True}
    return children


def assert_materials(db, unit):
    for m in _materials(db, [unit.id]):
        if (not m.cancelled and not _source_valid(db, m)) or m.needs_review:
            raise ResupplyConflict("本批配套来源已有更正或原质检情况变化，请先核对原料；原作业记录保留")


def execution_hold(db, uid):
    unit = _optional(db, lambda: db.query(Unit).filter_by(id=uid).populate_existing().one_or_none(), None)
    if unit is not None:
        try:
            assert_materials(db, unit)
        except ResupplyConflict as error:
            return str(error)
    return None


def inbound_children(db, unit, rows):
    assert_materials(db, unit)
    children = effective_children(db, unit)
    for child in children:
        source = child.get("qualified_source")
        if not source:
            continue
        if any(r.sku == child.get("sku") for r in rows):
            raise ResupplyConflict("同一子件同时有本批来货和原料来源，请先核对，避免重复入库")
        if source["mode"] == "lingxing_stock":
            child["source"] = "stock"
        else:
            original = db.get(Item, source["source_item_id"])
            child["source"], child["order_sns"] = "purchased", [original.order_sn]
    return children


def materials_context(db, uid, user):
    _require(db)
    unit = db.get(Unit, uid)
    if not unit:
        raise LookupError("本批质检记录不存在")
    rows = db.query(Item).filter_by(unit_id=uid).all()
    existing = _materials(db, [uid])
    candidates = []
    missing = [c for c in unit.combo_children_json or [] if not any(r.sku == c.get("sku") for r in rows)]
    skus = {c.get("sku") for c in missing}
    if skus:
        eligible = db.query(Item).join(Unit, Item.unit_id == Unit.id).filter(
            Item.sku.in_(skus), Item.unit_id != uid, Unit.plan_sn == unit.plan_sn,
            Unit.target_sku == unit.target_sku, Unit.wid == unit.wid,
            Unit.status.notin_(("已终止", "挂起", "运营驳回", "待运营确认")),
            or_(Item.status == "质检完成", Item.precheck_at.isnot(None) & Item.exception_id.is_(None)))
        for row in eligible.order_by(Item.id.desc()).limit(201):
            original = db.get(Unit, row.unit_id)
            if (original and original.wid == unit.wid and original.plan_sn == unit.plan_sn
                    and original.target_sku == unit.target_sku
                    and (row.status == "质检完成" or (row.precheck_at and not row.exception_id))):
                candidates.append({**_item(db, row), "prechecked": row.status != "质检完成",
                    "quantity": row.quantity_actual, "note": "原记录仅作来源依据；请核对留下的是合格且尚未用掉的实物"})
    history, cut = _history(db, "unit:" + str(uid))
    return {"unit_id": uid, "target_sku": unit.target_sku, "status": unit.status,
        "revision": _revision(db, "unit:" + str(uid)), "missing": missing,
        "can_save": unit.kind == "combo" and not unit.board_no and not unit.lingxing_json
            and unit.status in ("待质检", "质检中", "运营驳回"),
        "materials": [{"id": m.id, "sku": m.sku, "mode": m.mode,
            "source_item_id": m.source_item_id, "quantity": m.quantity,
            "cancelled": m.cancelled, "needs_review": m.needs_review or not _source_valid(db, m),
            "actor": m.created_by_name, "at": m.created_at.isoformat()} for m in existing],
        "candidates": candidates[:200], "history": history, "truncated": cut or len(candidates) > 200}


def _known_unused(db, row):
    """A known upper bound only. Unknown history never becomes a zero balance."""
    if row.quantity_actual is None:
        return None
    if row.exception_id and row.exception_quantity is None:
        return None
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    unit = db.get(Unit, row.unit_id)
    rate = next((int(c.get("rate") or 1) for c in unit.combo_children_json or [] if c.get("sku") == row.sku), 1)
    records = _optional(db, lambda: db.query(WarehouseInboundRecord).filter_by(unit_id=unit.id).all(), None)
    if records is None:
        return None
    consumed = sum(int(r.good_num or 0) + int(r.bad_num or 0) for r in records) * rate
    
    if unit.board_no and not records:
        return None
    return max(0, row.quantity_actual - int(row.exception_quantity or 0) - consumed)


def _check_reservation(db, row, quantity, exclude_id=None):
    _lock(db, "source-item:" + str(row.id))
    existing = db.query(Material).filter(Material.source_item_id == row.id,
        or_(Material.cancelled.is_(False), Material.needs_review.is_(True)))
    if exclude_id is not None:
        existing = existing.filter(Material.id != exclude_id)
    existing = existing.all()
    available = _known_unused(db, row)
    exclude_unit = db.get(Material, exclude_id).unit_id if exclude_id is not None else None
    used_elsewhere = _used_from_source(db, row, exclude_unit=exclude_unit)
    
    
    if available is not None and (available - used_elsewhere <= 0 or (quantity is not None
            and sum(m.quantity or 0 for m in existing) + quantity > available)):
        raise ResupplyConflict("已知余料不足，请核对原批已用数量或改选真实来源")
    return available


def _used_from_source(db, row, exclude_unit=None):
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    units = {u for u, in db.query(Material.unit_id).filter(Material.source_item_id == row.id,
        or_(Material.cancelled.is_(False), Material.needs_review.is_(True))).distinct() if u != exclude_unit}
    used = 0
    for uid in units:
        unit = db.get(Unit, uid)
        rate = next((int(c.get("rate") or 1) for c in unit.combo_children_json or [] if c.get("sku") == row.sku), 1)
        used += sum(int(r.good_num or 0) + int(r.bad_num or 0) for r in
                    db.query(WarehouseInboundRecord).filter_by(unit_id=uid)) * rate
    return used


def assert_inbound_quantity(db, unit, quantity):
    """Apply actual input only at stock-in; optional QC counts are not fabricated."""
    assert_materials(db, unit)
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    previous = sum(int(r.good_num or 0) + int(r.bad_num or 0) for r in
        db.query(WarehouseInboundRecord).filter_by(unit_id=unit.id))
    for material in _materials(db, [unit.id]):
        if material.cancelled:
            continue
        rate = next(int(c.get("rate") or 1) for c in unit.combo_children_json if c.get("sku") == material.sku)
        cap = material.quantity
        if material.source_item_id:
            row = db.get(Item, material.source_item_id)
            _lock(db, "source-item:" + str(row.id))
            actual = _known_unused(db, row)
            if actual is not None:
                actual -= _used_from_source(db, row, exclude_unit=unit.id)
                cap = actual if cap is None else min(cap, actual)
        if cap is not None and (previous + quantity) * rate > cap:
            raise ResupplyConflict("本次加上已入库数量超过这份已知配套余料，请核对实际来源后再办理")
    
    for row in db.query(Item).filter_by(unit_id=unit.id):
        reserved = _optional(db, lambda: db.query(Material).filter(Material.source_item_id == row.id,
            or_(Material.cancelled.is_(False), Material.needs_review.is_(True))).all(), [])
        if not reserved:
            continue
        _lock(db, "source-item:" + str(row.id))
        if any(m.quantity is None for m in reserved):
            raise ResupplyConflict("本批合格余料已用于另一批且使用数量未记录，请先核对余料，避免重复入库")
        rate = next((int(c.get("rate") or 1) for c in unit.combo_children_json or []
                     if c.get("sku") == row.sku), 1)
        if row.quantity_actual is not None and (previous + quantity) * rate + sum(m.quantity for m in reserved) > row.quantity_actual:
            raise ResupplyConflict("本批原料部分已用于补发配套，请核对剩余可用实物，避免重复入库")


def lock_for_inbound(db, uid):
    """A new source reservation must not race an original combo stock-in."""
    unit = _optional(db, lambda: db.get(Unit, uid), None)
    involved = bool(unit and unit.kind == "combo")
    if involved:
        from . import procurement, service
        procurement.lock_round(db, unit.plan_sn, unit.target_sku)
        service._lock_unit(db, uid)
    return bool(involved)


def material_act(db, uid, req, user):
    subject = "unit:" + str(uid)
    digest, replay = _start(db, subject, req, user)
    if replay:
        return replay
    from . import procurement, service
    identity = db.get(Unit, uid)
    if not identity:
        raise LookupError("本批质检记录不存在")
    procurement.lock_round(db, identity.plan_sn, identity.target_sku)
    unit = service._lock_unit(db, uid)
    _lock(db, subject)
    if req.expected_revision != _revision(db, subject):
        raise ResupplyConflict("配套来源已更新，请保留输入并重新核对")
    if req.action == "record_quantity":
        material = db.query(Material).filter_by(id=req.material_id, unit_id=uid).with_for_update().one_or_none()
        if not material:
            raise LookupError("原配套来源不存在")
        before = {"material_id": material.id, "quantity": material.quantity, "needs_review": material.needs_review}
        material.quantity = req.quantity
        from purchase_warehouse.inbound.models import WarehouseInboundRecord
        used = sum(int(r.good_num or 0) + int(r.bad_num or 0) for r in
            db.query(WarehouseInboundRecord).filter_by(unit_id=uid))
        rate = next((int(c.get("rate") or 1) for c in unit.combo_children_json or [] if c.get("sku") == material.sku), 1)
        quantity_review = req.quantity is not None and req.quantity < used * rate
        if material.source_item_id:
            _lock(db, "source-item:" + str(material.source_item_id))
            available = _known_unused(db, db.get(Item, material.source_item_id))
            others = db.query(Material).filter(Material.source_item_id == material.source_item_id,
                Material.id != material.id, or_(Material.cancelled.is_(False), Material.needs_review.is_(True))).all()
            if available is not None and req.quantity is not None:
                quantity_review = quantity_review or (sum(m.quantity or 0 for m in others) + req.quantity > available)
        if quantity_review or material.snapshot_json.get("quantity_review"):
            material.needs_review = bool(quantity_review or material.cancelled)
        material.snapshot_json = {**material.snapshot_json, "quantity_review": quantity_review}
        return _record(db, subject, req, user, digest, before,
            {"material_id": material.id, "quantity": req.quantity, "needs_review": material.needs_review,
             "actual_history_preserved": True})
    if req.action in ("remove", "restore"):
        material = db.query(Material).filter_by(id=req.material_id, unit_id=uid).with_for_update().one_or_none()
        if not material or material.cancelled != (req.action == "restore"):
            raise ResupplyConflict("原配套来源已变化或不存在")
        before = {"material_id": material.id, "cancelled": material.cancelled, "needs_review": material.needs_review}
        if req.action == "restore":
            if db.query(Material.id).filter_by(active_key=f"{uid}:{material.sku}").first():
                raise ResupplyConflict("已有其他配套来源，不能同时恢复两份")
            material.cancelled, material.needs_review = False, False
            if not _source_valid(db, material):
                raise ResupplyConflict("原来源情况已有变化，请先核对原事实，不能直接恢复")
            if material.source_item_id:
                _check_reservation(db, db.get(Item, material.source_item_id), material.quantity, material.id)
            material.active_key = f"{uid}:{material.sku}"
        else:
            material.cancelled, material.active_key = True, None
        
            material.needs_review = bool(unit.board_no or unit.lingxing_json
                or unit.status not in ("待质检", "质检中", "运营驳回"))
        return _record(db, subject, req, user, digest, before,
            {"material_id": material.id, "cancelled": material.cancelled, "needs_review": material.needs_review})
    if unit.board_no or unit.lingxing_json or unit.status not in ("待质检", "质检中", "运营驳回"):
        raise ResupplyConflict("本批已送审、交接或结束；可补记更正原事实，不能替换已执行的原料")
    child = next((c for c in unit.combo_children_json or [] if c.get("sku") == req.sku), None)
    if unit.kind != "combo" or not child:
        raise ResupplyConflict("请先核对本批加工计划及子件采购来源")
    if db.query(Item.id).filter_by(unit_id=uid, sku=req.sku).first():
        raise ResupplyConflict("本批已有这件新到货，请质检这批实物，不能用原料来源替代")
    if db.query(Material.id).filter_by(active_key=f"{uid}:{req.sku}").first():
        raise ResupplyConflict("本批已有这件配套来源，需要更正时先撤销原记录")
    snapshot = {"human_confirmed_qualified_unused": True, "erp_verified": False}
    if req.source_item_id:
        _lock(db, "source-item:" + str(req.source_item_id))
        row = db.query(Item).filter_by(id=req.source_item_id).populate_existing().one_or_none()
        original = db.query(Unit).filter_by(id=row.unit_id).populate_existing().one_or_none() if row else None
        if (not original or original.id == uid or row.sku != req.sku or original.wid != unit.wid
                or original.plan_sn != unit.plan_sn or original.target_sku != unit.target_sku or not row.order_sn):
            raise ResupplyConflict("原合格余料必须来自同目的仓、相同子件的原质检记录")
        available = _check_reservation(db, row, req.quantity)
        snapshot.update({"source_unit_id": original.id, "order_sn": row.order_sn,
                         "item_id": row.item_id, "quantity_upper_bound": available})
    material = Material(unit_id=uid, sku=req.sku, active_key=f"{uid}:{req.sku}", mode=req.mode,
        source_item_id=req.source_item_id, quantity=req.quantity, snapshot_json=snapshot,
        cancelled=False, needs_review=False, created_by=user.id, created_by_name=_name(user), created_at=datetime.now())
    if not _source_valid(db, material):
        raise ResupplyConflict("原料未有合格依据、已转异常或采购归属待核对，请先核实原记录")
    db.add(material)
    db.flush()
    return _record(db, subject, req, user, digest, None, {"material_id": material.id,
        "sku": req.sku, "mode": req.mode, "source_item_id": req.source_item_id,
        "quantity": req.quantity, **snapshot}, material_id=material.id)
