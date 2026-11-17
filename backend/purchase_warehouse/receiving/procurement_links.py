"""现场确认本箱采购货品；与实物箱身份、领星物流资料分开保存。"""
from datetime import datetime
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
import re

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from . import erp_source, service
from .models import WarehousePackage


class ProcurementCorrectionConflict(ValueError):
    pass


def has_explicit_scope(package):
    return any(isinstance(row, dict) and "selected_items" in row
               for row in (package.matched_orders_json or []))


def internal_number(request_id):
    if not re.fullmatch(r"[a-fA-F0-9]{14}", request_id or ""):
        raise ValueError("内部箱登记凭据无效，请重新打开登记表单")
    return "MWRC" + request_id.upper()


def _assert_actor(package, user, *, can_manage=False, can_qc=False):
    if ((getattr(user, "id", None) is None or user.id != package.received_by)
            and not can_manage and not can_qc):
        raise PermissionError("只有原登记人、质检员或云仓主管可以补关联")


def _selected_rows(selected_items):
    identities = [((item["order_sn"] if isinstance(item, dict) else item.order_sn).strip(),
                   item["item_id"] if isinstance(item, dict) else item.item_id) for item in selected_items]
    if not identities or len(set(identities)) != len(identities):
        raise ValueError("请选择要关联的采购货品，不能重复选择同一采购明细")
    try:
        rows = erp_source.fetch_selected_purchase_items(identities)
    except Exception as exc:
        raise ValueError("采购资料暂时无法读取，请稍后重试，本箱资料未修改") from exc
    found = {(row.get("order_sn"), row.get("item_id")) for row in rows}
    if found != set(identities) or len(rows) != len(identities):
        raise ValueError("所选采购明细已变化或不存在，请重新查询后核对")
    if any(not row.get("sku") or row.get("supplier_id") is None or row.get("wid") is None
           for row in rows):
        raise ValueError("采购明细缺少货品、供应商或目的仓资料，请核对后重试")
    return rows


def _check_resupply(db, package, rows):
    if not package.is_resupply:
        return
    from purchase_warehouse.exception_center.models import (
        WarehouseException, WarehouseExceptionResolution,
    )
    resolution = db.get(WarehouseExceptionResolution, package.resolution_id)
    exception = db.get(WarehouseException, resolution.exception_id) if resolution else None
    if (exception is None or not exception.order_sn or not exception.sku
            or any(row.get("order_sn") != exception.order_sn
                   or row.get("sku") != exception.sku for row in rows)):
        raise ValueError("这箱已关联原异常补发，只能选择原采购单对应货品；请先核对原异常")


def _refresh_resupply_reference(db, package):
    """在人工保存时补回晚登记的精确运单关联；查询原箱仍然只读。"""
    numbers = [package.logistics_no, *service.verified_waybill_numbers(db, package.id)]
    matches = [(number, found) for number in dict.fromkeys(numbers)
               if (found := service.resupply_info(db, number)) is not None]
    ids = {found["resolution_id"] for _, found in matches}
    if package.is_resupply and package.resolution_id is not None:
        ids.add(package.resolution_id)
    if len(ids) > 1:
        raise ValueError("本箱已核实号码对应不同原异常，请核对补发归属，不会自动选择或结案")
    if matches:
        provenance = _resupply_provenance(package)
        if not package.is_resupply or (provenance and not provenance.get("withdrawn")):
            provenance = {"resolution_id": matches[0][1]["resolution_id"],
                "basis_numbers": [number for number, _ in matches],
                "at": datetime.now().isoformat(), "withdrawn": False}
            _set_resupply_provenance(package, provenance)
        resupply = matches[0][1]
        package.is_resupply = True
        package.resolution_id = resupply["resolution_id"]


def _resupply_provenance(package):
    return next((dict(order["resupply_auto_link"]) for order in (package.matched_orders_json or [])
                 if isinstance(order, dict) and isinstance(order.get("resupply_auto_link"), dict)), None)


def _set_resupply_provenance(package, value):
    orders = deepcopy(package.matched_orders_json or []) or [{}]
    for order in orders:
        order["resupply_auto_link"] = deepcopy(value)
    package.matched_orders_json = orders


def _withdraw_alias_resupply(db, package, number):
    provenance = _resupply_provenance(package)
    if (not provenance or provenance.get("withdrawn") or number not in provenance.get("basis_numbers", [])
            or not package.is_resupply or provenance.get("resolution_id") != package.resolution_id):
        return
    numbers = [package.logistics_no, *service.verified_waybill_numbers(db, package.id)]
    supported = [candidate for candidate in dict.fromkeys(numbers)
                 if (found := service.resupply_info(db, candidate)) is not None
                 and found["resolution_id"] == package.resolution_id]
    if supported:
        _set_resupply_provenance(package, {**provenance, "basis_numbers": supported})
        return
    
    
    package.is_resupply, package.resolution_id = False, None
    _set_resupply_provenance(package, {**provenance, "withdrawn": True,
        "withdrawn_number": number, "withdrawn_at": datetime.now().isoformat()})


def _summaries(rows, user, previous):
    at = datetime.now().isoformat()
    history = next((order.get("manual_link", {}).get("previous", [])
                    for order in (previous or []) if order.get("manual_link")), [])
    omitted = next((order.get("manual_link", {}).get("previous_omitted", 0)
                    for order in (previous or []) if order.get("manual_link")), 0)
    if previous:
        snapshot = []
        for order in previous:
            old = {key: value for key, value in order.items() if key != "manual_link"}
            if order.get("manual_link"):
                old["manual_link"] = {key: value for key, value in order["manual_link"].items()
                                      if key != "previous"}
            snapshot.append(old)
        history = list(history) + [{"orders": snapshot, "replaced_at": at,
                                   "by_id": getattr(user, "id", None)}]
    omitted += max(0, len(history) - 20)
    history = history[-20:]
    grouped = {}
    for row in rows:
        sn = row["order_sn"]
        entry = grouped.setdefault(sn, {
            "order_sn": sn, "supplier_name": row.get("supplier_name"),
            "sku_count": 0, "selected_items": [],
            "manual_link": {"at": at, "by_id": getattr(user, "id", None),
                            "by_name": getattr(user, "full_name", None)
                            or getattr(user, "username", None), "previous": history,
                            "previous_omitted": omitted},
        })
        entry["sku_count"] += 1
        entry["selected_items"].append({"order_sn": sn, "item_id": row["item_id"],
                                         "sku": row.get("sku"),
                                         "product_name": row.get("product_name")})
    if not grouped:
        values = [{"selected_items": [], "assignment_status": "unverified",
                 "manual_link": {"at": at, "by_id": getattr(user, "id", None),
                     "by_name": getattr(user, "full_name", None)
                     or getattr(user, "username", None), "previous": history,
                     "previous_omitted": omitted}}]
    else:
        values = list(grouped.values())
    provenance = next((order.get("resupply_auto_link") for order in (previous or [])
                       if isinstance(order.get("resupply_auto_link"), dict)), None)
    if provenance:
        for order in values:
            order["resupply_auto_link"] = deepcopy(provenance)
    return values


def _identities(orders):
    return {(item.get("order_sn"), item.get("item_id"))
            for order in (orders or []) for item in order.get("selected_items", [])}


def revision(package):
    cancelled = package.registration_cancelled_at
    if not package.matched_orders_json and not cancelled:
        return None
    return sha256(json.dumps({"orders": package.matched_orders_json,
                             "cancelled_at": cancelled.isoformat() if cancelled else None}, sort_keys=True,
                             ensure_ascii=False, default=str).encode()).hexdigest()


def context(db, package_id, user, *, can_manage=False, can_qc=False):
    package = db.get(WarehousePackage, package_id)
    if package is None:
        raise LookupError("包裹不存在")
    _assert_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    from purchase_warehouse.qc.service import assert_package_procurement_editable
    blocked = None
    try:
        assert_package_procurement_editable(db, package)
    except ValueError as exc:
        blocked = str(exc)
    if package.registration_cancelled_at:
        blocked = "原登记已撤销，需要时恢复这条原记录，不会另记一箱"
    orders = package.matched_orders_json or []
    return {"package_id": package.id, "logistics_no": package.logistics_no,
            "order_sns": [order["order_sn"] for order in orders if order.get("order_sn")],
            "selected_items": [dict(item) for order in orders
                               for item in order.get("selected_items", [])],
            "revision": revision(package), "can_edit": blocked is None,
            "can_correct": bool(can_manage or can_qc), **_review_fields(package),
            "registration_cancelled": bool(package.registration_cancelled_at),
            "can_cancel": bool((can_manage or can_qc) and not package.registration_cancelled_at
                               and blocked is None),
            "can_restore": bool((can_manage or can_qc) and package.registration_cancelled_at),
            "verified_logistics_numbers": service.verified_waybill_numbers(db, package.id),
            "blocked_reason": blocked,
            "last_actor_id": next((order.get("manual_link", {}).get("by_id")
                                   for order in orders if order.get("manual_link")), None)}


def link_purchase(db, package_id, req, user, *, can_manage=False, can_qc=False):
    package = (db.query(WarehousePackage).filter_by(id=package_id)
               .populate_existing().with_for_update().one_or_none())
    if package is None:
        raise LookupError("包裹不存在")
    _assert_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    if package.registration_cancelled_at:
        raise ValueError("原登记已撤销，请先核对并恢复原登记，不会另记一箱")
    rows = _selected_rows(req.selected_items)
    requested = {(row["order_sn"], row["item_id"]) for row in rows}
    if has_explicit_scope(package) and requested == _identities(package.matched_orders_json):
        _refresh_resupply_reference(db, package)
        _check_resupply(db, package, rows)
        return result(package, existing=True)
    if req.expected_revision != revision(package):
        raise ValueError("这箱采购关联已被其他操作更新，请重新打开核对后再保存")
    _refresh_resupply_reference(db, package)
    _check_resupply(db, package, rows)
    from purchase_warehouse.qc.service import (
        assert_package_procurement_editable, rebuild_package_procurement_scope,
    )
    assert_package_procurement_editable(db, package)
    package.matched_orders_json = _summaries(rows, user, package.matched_orders_json)
    package.match_status = "matched"
    if not package.company:
        package.company = service.SOURCE_COMPANY
    db.flush()
    rebuild_package_procurement_scope(db, package, source_rows=rows)
    return result(package)


def result(package, *, existing=False):
    return dict(service._registration_result(package), existing=existing,
                revision=revision(package), **_review_fields(package),
                last_actor_id=next((order.get("manual_link", {}).get("by_id")
                                   for order in (package.matched_orders_json or [])
                                   if order.get("manual_link")), None),
                received_at=package.received_at.isoformat() if package.received_at else None,
                package_photo_url=package.package_photo_url,
                label_photo_url=package.label_photo_url)


def _review_fields(package):
    from purchase_warehouse.qc.procurement import assignment_review
    review = assignment_review(package)
    return {"review_required": review.get("status") in ("unverified", "history_review"),
            "review_status": review.get("status"),
            "affected_unit_ids": review.get("unit_ids", []),
            "correction_request_id": review.get("request_id")}


def _correction_table(db):
    from .procurement_models import WarehouseProcurementCorrection
    try:
        with db.begin_nested():
            db.query(WarehouseProcurementCorrection.id).limit(0).all()
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            raise ValueError("采购关联补救尚未完成数据库升级，原记录未修改，请联系管理员") from exc
        raise
    return WarehouseProcurementCorrection


def _correction_actor(package, user, *, can_manage=False, can_qc=False):
    _assert_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    if not can_manage and not can_qc:
        raise PermissionError("采购关联补救由质检员或云仓主管核对，原收货记录保留")


def _snapshot_rows(rows):
    return [{column.name: (value.isoformat() if isinstance(value, datetime) else
                          str(value) if isinstance(value, Decimal) else deepcopy(value))
             for column in row.__table__.columns
             for value in [getattr(row, column.name)]} for row in rows if row is not None]


def correction_status(db, package_id, request_id, user, *, can_manage=False, can_qc=False):
    package = db.get(WarehousePackage, package_id)
    if package is None:
        raise LookupError("包裹不存在")
    _correction_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    model = _correction_table(db)
    receipt = db.query(model).filter_by(package_id=package.id, request_id=str(request_id)).one_or_none()
    return ({"found": True, **deepcopy(receipt.receipt_json), "existing": True}
            if receipt else {"found": False})


def reconcile_purchase(db, package_id, req, user, *, can_manage=False, can_qc=False):
    """显式补救原箱；先保存事实与审计，绝不把已有质量／库存结果改挂成新采购。"""
    from purchase_warehouse.qc import procurement, quantity_operations

    package = (db.query(WarehousePackage).filter_by(id=package_id)
               .populate_existing().with_for_update().one_or_none())
    if package is None:
        raise LookupError("包裹不存在")
    _correction_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    model = _correction_table(db)
    request_id = str(req.request_id)
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "purchase-correction:" + request_id})
    payload = req.model_dump(mode="json")
    digest = sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    previous = db.query(model).filter_by(request_id=request_id).one_or_none()
    if previous:
        if previous.package_id != package.id or previous.payload_sha256 != digest:
            raise ProcurementCorrectionConflict("这次操作凭据已用于不同内容，请重新核对原记录")
        return {**deepcopy(previous.receipt_json), "existing": True}
    if package.registration_cancelled_at:
        raise ValueError("原登记已撤销，请先核对并恢复原登记，再补充采购关联")
    if req.expected_revision != revision(package):
        raise ProcurementCorrectionConflict("这箱采购关联已更新，请重新打开原记录核对；输入无需丢弃")
    rows = _selected_rows(req.selected_items) if req.selected_items else []
    _refresh_resupply_reference(db, package)
    if rows:
        _check_resupply(db, package, rows)
    old, units, historical = procurement.correction_scope(db, package)
    
    ambiguous = (not (len(old) == len(rows) == 1)
                 and any(r.picked_at or r.arrival_fact_id for r in old))
    review_required = historical or ambiguous or not rows
    before = deepcopy(package.matched_orders_json or [])
    original_facts = {"orders": before, "qc_items": _snapshot_rows(old),
                      "qc_units": _snapshot_rows(units)}
    quantity_operations.reconcile_package_assignment(db, package, rows, user,
        review_required=review_required, request_id=request_id)
    orders = _summaries(rows, user, before)
    status = "unverified" if not rows else "history_review" if review_required else "corrected"
    affected_items = [r.id for r in old]
    affected_units = sorted({r.unit_id for r in old if r.unit_id})
    for order in orders:
        order["assignment_review"] = {"status": status, "unit_ids": affected_units,
            "item_ids": affected_items, "request_id": request_id,
            "at": datetime.now().isoformat(), "by_id": getattr(user, "id", None)}
    package.matched_orders_json = orders
    package.match_status = "matched" if rows else "unmatched"
    if rows and not package.company:
        package.company = service.SOURCE_COMPANY
    if not review_required:
        procurement.correct_unworked_scope(db, package, old, rows)
    db.flush()
    receipt = result(package)
    receipt["message"] = ("采购归属待核实，原数量、照片和检查结果保留。" if not rows else
        "采购关联更正已记录；已有质量或交付结果保留原归属，相关事项待核对。" if review_required else
        "采购关联已更正，原箱、数量和取件记录保留。")
    db.add(model(package_id=package.id, request_id=request_id, payload_sha256=digest,
        before_json=original_facts, after_json=deepcopy(orders), affected_item_ids=affected_items,
        affected_unit_ids=affected_units, status=status, receipt_json=deepcopy(receipt),
        created_at=datetime.now(), created_by=getattr(user, "id", None),
        created_by_name=getattr(user, "full_name", None) or getattr(user, "username", None)))
    db.flush()
    return receipt


def correct_registration(db, package_id, req, user, *, can_manage=False, can_qc=False):
    """核实号码或软撤销原登记；原箱ID、旧标签和已有作业快照不改。"""
    from purchase_warehouse.qc import procurement
    from purchase_warehouse.waybills import lock_waybill_family, normalize_waybill
    from .procurement_models import WarehousePackageWaybillAlias

    number = None
    if req.action in ("waybill", "remove_waybill"):
        number = normalize_waybill(req.logistics_no)
        if req.action == "waybill" and (re.fullmatch(r"PO\d+", number, re.I) or number.startswith("MWRC")):
            raise ValueError("这里填写实物面单上的真实运单；原内部箱号和旧标签仍然保留")
        
        lock_waybill_family(db, number)
    package = (db.query(WarehousePackage).filter_by(id=package_id)
               .populate_existing().with_for_update().one_or_none())
    if package is None:
        raise LookupError("包裹不存在")
    _correction_actor(package, user, can_manage=can_manage, can_qc=can_qc)
    model = _correction_table(db)
    request_id = str(req.request_id)
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "purchase-correction:" + request_id})
    digest = sha256(json.dumps(req.model_dump(mode="json"), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    previous = db.query(model).filter_by(request_id=request_id).one_or_none()
    if previous:
        if previous.package_id != package.id or previous.kind != req.action or previous.payload_sha256 != digest:
            raise ProcurementCorrectionConflict("这次操作凭据已用于不同内容，请重新核对原记录")
        return {**deepcopy(previous.receipt_json), "existing": True}
    if req.expected_revision != revision(package):
        raise ProcurementCorrectionConflict("原记录已更新，请重新打开核对；本次未改动原箱")
    old, units, historical = procurement.correction_scope(db, package)
    affected_unit_ids = sorted({r.unit_id for r in old if r.unit_id})
    before = {"package": _snapshot_rows([package])[0], "qc_items": _snapshot_rows(old),
              "qc_units": _snapshot_rows(units),
              "verified_logistics_numbers": service.verified_waybill_numbers(db, package.id)}
    if req.action == "waybill":
        if package.registration_cancelled_at:
            raise ValueError("原登记已撤销，请先核对并恢复原记录")
        owner = service.find_package_by_number(db, number)
        if owner is not None and owner.id != package.id:
            raise ProcurementCorrectionConflict("这个运单已属于另一条收货记录，请核对两箱实物，不会自动合并")
        family = service._identity_context(db, number, None)
        if family["identity_status"] != "new":
            raise ValueError("这个号码涉及多箱母单关系，请先核对具体箱，不能当作单箱的核实号")
        if owner is None:
            db.add(WarehousePackageWaybillAlias(package_id=package.id, number=number,
                created_at=datetime.now(), created_by=getattr(user, "id", None),
                created_by_name=getattr(user, "full_name", None) or getattr(user, "username", None)))
        message = "核实运单已保存；旧标签和核实号都打开原箱，原照片、时间和作业结果保留。"
    elif req.action == "remove_waybill":
        if number == package.logistics_no:
            raise ValueError("原箱号和旧标签需要保留；这里只能撤销后来误录的核实号")
        alias = (db.query(WarehousePackageWaybillAlias).filter_by(number=number)
                 .with_for_update().one_or_none())
        if alias is None or alias.package_id != package.id:
            raise ProcurementCorrectionConflict("这个号码不再是本箱的核实号，请重新核对原记录")
        db.delete(alias)
        message = "误录的核实号已撤销，原箱和旧标签保留；该号码不再指向或占用本箱。"
    elif req.action == "cancel":
        if historical or any(r.picked_at or r.arrival_fact_id for r in old):
            raise ValueError("原登记已有取件、实收或后续作业，不能撤销历史；请更正原记录或处理相应事项")
        package.registration_cancelled_at = package.registration_cancelled_at or datetime.now()
        package.registration_cancelled_by = getattr(user, "id", None)
        package.registration_cancelled_by_name = getattr(user, "full_name", None) or getattr(user, "username", None)
        
        for row in old:
            row.unit_id = None
        db.flush()
        from purchase_warehouse.qc.models import WarehouseQcItem
        for unit in units:
            remaining = db.query(WarehouseQcItem).filter_by(unit_id=unit.id).order_by(WarehouseQcItem.id).all()
            warehouses = [r for r in remaining if r.wid is not None]
            unit.children_ready_at = None
            unit.wid = warehouses[0].wid if warehouses else None
            unit.warehouse_name = warehouses[0].warehouse_name if warehouses else None
            unit.warehouse_mixed = len({r.wid for r in warehouses}) > 1
        message = "误登记已撤销，原记录和照片保留；旧标签仍可查看，需要时可恢复原登记。"
    else:
        package.registration_cancelled_at = None
        package.registration_cancelled_by = None
        package.registration_cancelled_by_name = None
        from purchase_warehouse.qc import service as qc_service
        qc_service.ensure_units(db, package.id, scope_change=True)
        message = "原登记已恢复，没有重复登记一箱，也未新增库存。"
    orders = deepcopy(package.matched_orders_json or []) or [{}]
    for order in orders:
        order["record_correction"] = {"kind": req.action, "request_id": request_id,
                                      "at": datetime.now().isoformat(), "by_id": getattr(user, "id", None)}
    package.matched_orders_json = orders
    db.flush()
    if req.action == "waybill":
        _refresh_resupply_reference(db, package)
    elif req.action == "remove_waybill":
        _withdraw_alias_resupply(db, package, number)
    receipt = {**result(package), "verified_logistics_numbers": service.verified_waybill_numbers(db, package.id),
               "message": message}
    db.add(model(package_id=package.id, kind=req.action, request_id=request_id, payload_sha256=digest,
        before_json=before, after_json={"package": _snapshot_rows([package])[0],
            "verified_logistics_numbers": receipt["verified_logistics_numbers"]},
        affected_item_ids=[r.id for r in old], affected_unit_ids=affected_unit_ids,
        status="registration_cancelled" if package.registration_cancelled_at else "corrected",
        receipt_json=deepcopy(receipt), created_at=datetime.now(), created_by=getattr(user, "id", None),
        created_by_name=getattr(user, "full_name", None) or getattr(user, "username", None)))
    db.flush()
    return receipt


def get_internal(db, request_id, user, *, can_manage=False):
    package = db.query(WarehousePackage).filter_by(logistics_no=internal_number(request_id)).one_or_none()
    if package is None:
        raise LookupError("本次尚未登记，可以保留原表单重试")
    if package.no_source != "internal":
        raise ValueError("该号码不是内部箱号，请核对原记录")
    _assert_actor(package, user, can_manage=can_manage)
    return result(package, existing=True)


def register_internal(db, req, user, *, can_manage=False):
    number = internal_number(req.request_id)
    package = (db.query(WarehousePackage).filter_by(logistics_no=number)
               .with_for_update().one_or_none())
    if package is not None:
        return get_internal(db, req.request_id, user, can_manage=can_manage)
    if not (req.package_photo_url or "").strip():
        raise ValueError("无运单登记请先拍摄本箱整体照片")
    if not (req.staging_location or "").strip():
        raise ValueError("请选择暂存位")
    rows = _selected_rows(req.selected_items) if req.selected_items else []
    package = WarehousePackage(
        logistics_no=number, no_source="internal", status="已签收",
        match_status="matched" if rows else "unmatched",
        matched_orders_json=_summaries(rows, user, []) if rows else [],
        company=service.SOURCE_COMPANY if rows else (req.company or None),
        staging_location=req.staging_location.strip(), arrival_status=req.arrival_status,
        remark=(req.remark or "").strip() or None,
        package_photo_url=req.package_photo_url,
        label_photo_url=(req.label_photo_url or "").strip() or None,
        received_by=getattr(user, "id", None),
        received_by_name=getattr(user, "full_name", None) or getattr(user, "username", None),
        received_at=datetime.now(), is_resupply=False,
    )
    try:
        with db.begin_nested():
            db.add(package)
            db.flush()
    except IntegrityError:
        return get_internal(db, req.request_id, user, can_manage=can_manage)
    return result(package)
