"""本箱人工采购范围；候选采购单不能代替实物到货事实。"""
from .models import WarehouseQcItem, WarehouseQcReviewEvent, WarehouseQcUnit


def selected_items(package):
    """None 为旧自动匹配；有显式范围时绝不退回整张 PO。"""
    orders = package.matched_orders_json or []
    
    
    if any(isinstance(o, dict) and (o.get("assignment_status") == "unverified"
           or (o.get("assignment_review") or {}).get("status") == "unverified")
           for o in orders):
        return {}
    if not any(isinstance(o, dict) and "selected_items" in o for o in orders):
        return None
    selected = {}
    for order in orders:
        sn = order.get("order_sn") if isinstance(order, dict) else None
        items = order.get("selected_items") if isinstance(order, dict) else None
        if not sn or not isinstance(items, list) or not items:
            raise ValueError("本箱采购关联范围不完整，请重新核对")
        for item in items:
            if (not isinstance(item, dict) or item.get("order_sn") != sn
                    or type(item.get("item_id")) is not int or item["item_id"] <= 0):
                raise ValueError("本箱采购明细身份不完整，请重新核对")
            selected[(sn, item["item_id"])] = item
    return selected


def package_contains_sku(package, order_sn, sku):
    """只缩小人工箱范围，保留其它自动匹配箱的既有口径。"""
    try:
        selected = selected_items(package)
    except ValueError:
        return False
    return selected is None or any(
        sn == order_sn and item.get("sku") == sku
        for (sn, _), item in selected.items()
    )


def fetch_selected_rows(package, lookup):
    if assignment_review(package).get("status") == "history_review":
        return []
    selected = selected_items(package)
    rows = []
    for sn in dict.fromkeys(sn for sn, _ in selected):
        rows.extend(lookup(sn))
    return validate_source_rows(package, rows)


def validate_source_rows(package, rows):
    selected = selected_items(package)
    if selected is None:
        raise ValueError("本箱尚未确认采购明细范围")
    found = {(r.get("order_sn"), r.get("item_id")): r for r in rows
             if (r.get("order_sn"), r.get("item_id")) in selected}
    if set(found) != set(selected):
        raise ValueError("选中的采购明细已变化或暂未同步，请重新查询核对")
    for row in found.values():
        if not row.get("sku") or row.get("supplier_id") is None or row.get("wid") is None:
            raise ValueError("采购明细缺少货品、供应商或目的仓资料，请核对后重试")
        chosen = selected[(row["order_sn"], row["item_id"])]
        if chosen.get("sku") and chosen["sku"] != row["sku"]:
            raise ValueError("选中的采购货品已变化，请重新查询核对")
    return list(found.values())


def _assert_unit_editable(db, unit):
    from purchase_warehouse.inbound.models import WarehouseInboundRecord

    if unit.status != "待质检" or any(getattr(unit, k) for k in (
            "qc_started_at", "qc_at", "qc_user_id", "review_at", "review_msg_id",
            "board_no", "board_loaded_at", "board_unloaded_at", "label_printed_at",
            "tag_printed_at", "lingxing_json", "ptp_urge_msg_id", "sample_photos_json")):
        raise ValueError("关联的质检已有作业或交接记录，不能直接更换采购关联")
    if (db.query(WarehouseInboundRecord.id).filter_by(unit_id=unit.id).first()
            or db.query(WarehouseQcReviewEvent.id).filter_by(unit_id=unit.id).first()):
        raise ValueError("关联的质检已有入库或操作记录，不能直接更换采购关联")


def lock_round(db, plan, target):
    
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": f"qc-round:{plan or ''}:{target}"})


def try_lock_round(db, plan, target):
    """整轮核对已锁箱子时，不等待反向持有轮次锁的旧录入请求。"""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        from sqlalchemy import text
        return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
                               {"key": f"qc-round:{plan or ''}:{target}"}).scalar())
    return True


def assert_destination_editable(db, got, row):
    """人工关联也不能把新货无痕并入另一箱已开工或已送审的范围。"""
    from . import service

    target = got.get("target_sku") or row.sku
    plan = got.get("plan_sn") or row.plan_sn
    lock_round(db, plan, target)
    unit = (db.query(WarehouseQcUnit)
            .filter_by(plan_sn=plan, target_sku=target)
            .order_by(WarehouseQcUnit.inspection_round.desc()).first())
    if unit is None:
        return
    unit = service._lock_unit(db, unit.id)
    if unit.status not in ("已终止", "质检完成"):
        _assert_unit_editable(db, unit)


def assert_editable(db, package):
    """原箱锁由收货端持有；与质检保存共用单元锁，保护已开始的作业。"""
    from . import service

    if package.status != "已签收":
        raise ValueError("这箱已进入后续作业，不能直接更换采购关联")
    rows = db.query(WarehouseQcItem).filter_by(package_id=package.id).all()
    unit_ids = sorted({r.unit_id for r in rows if r.unit_id})
    for unit in (db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(unit_ids))
                 .order_by(WarehouseQcUnit.plan_sn, WarehouseQcUnit.target_sku)):
        lock_round(db, unit.plan_sn, unit.target_sku)
    units = [service._lock_unit(db, uid) for uid in unit_ids]
    rows = (db.query(WarehouseQcItem).filter_by(package_id=package.id)
            .populate_existing().with_for_update().all())
    if any(r.status != "待质检" or r.quantity_actual is not None or r.arrival_fact_id is not None
           or any(getattr(r, k) is not None for k in (
               "picked_at", "precheck_at", "kid_label_printed_at", "qc_at",
               "qc_user_id", "exception_id", "exception_quantity", "exception_choice"))
           for r in rows):
        raise ValueError("这箱已取件、预检或有作业记录，不能直接更换采购关联")
    for unit in units:
        if unit is None:
            raise ValueError("关联的质检记录不完整，不能直接更换采购关联")
        _assert_unit_editable(db, unit)


def rebuild(db, package, *, source_rows=None):
    """只重建无作业的本箱快照；同单元其它箱的明细不变，不提交事务。"""
    from . import service
    from .source import fetch_items_by_order_sn

    assert_editable(db, package)
    rows = (validate_source_rows(package, source_rows) if source_rows is not None
            else fetch_selected_rows(package, fetch_items_by_order_sn))
    old = db.query(WarehouseQcItem).filter_by(package_id=package.id).all()
    unit_ids = {r.unit_id for r in old if r.unit_id}
    for row in old:
        db.delete(row)
    db.flush()
    for uid in unit_ids:
        unit = db.get(WarehouseQcUnit, uid)
        remaining = (db.query(WarehouseQcItem).filter_by(unit_id=uid)
                     .order_by(WarehouseQcItem.id).all())
        if not remaining:
            db.delete(unit)
        else:
            unit.children_ready_at = None
            
            warehouses = [row for row in remaining if row.wid is not None]
            unit.wid = warehouses[0].wid if warehouses else None
            unit.warehouse_name = warehouses[0].warehouse_name if warehouses else None
            unit.warehouse_mixed = len({row.wid for row in warehouses}) > 1
    db.flush()
    created = service._add_snapshot_rows(db, package, rows)
    return {"created": created, **service.ensure_units(db, package.id, scope_change=True)}


def assignment_review(package):
    return next((dict(o["assignment_review"]) for o in (package.matched_orders_json or [])
                 if isinstance(o, dict) and isinstance(o.get("assignment_review"), dict)), {})


def pending_review(db, unit_id):
    """供工作台及后续写入检查；旧结果不改名、不当成新采购的合格结论。"""
    from purchase_warehouse.receiving.models import WarehousePackage

    package_ids = {pid for pid, in db.query(WarehouseQcItem.package_id)
                   .filter_by(unit_id=unit_id) if pid is not None}
    for package in db.query(WarehousePackage).filter(WarehousePackage.id.in_(package_ids)).populate_existing():
        review = assignment_review(package)
        if (review.get("status") in ("unverified", "history_review")
                and unit_id in review.get("unit_ids", [])):
            return {"package_id": package.id, **review}
    return None


def correction_scope(db, package):
    """锁住原作业并区分可就地补正的取件记录与不可搬移的质量／交付历史。"""
    from . import service

    rows = db.query(WarehouseQcItem).filter_by(package_id=package.id).all()
    unit_ids = sorted({r.unit_id for r in rows if r.unit_id})
    for unit in (db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(unit_ids))
                 .order_by(WarehouseQcUnit.plan_sn, WarehouseQcUnit.target_sku)):
        lock_round(db, unit.plan_sn, unit.target_sku)
    units = [service._lock_unit(db, uid) for uid in unit_ids]
    rows = (db.query(WarehouseQcItem).filter_by(package_id=package.id)
            .populate_existing().with_for_update().all())
    historical = any(r.status != "待质检" or r.quantity_actual is not None
        or any(getattr(r, key) is not None for key in (
            "precheck_at", "kid_label_printed_at", "qc_at", "qc_user_id",
            "exception_id", "exception_quantity", "exception_choice")) for r in rows)
    for unit in units:
        if unit is None:
            historical = True
            continue
        try:
            _assert_unit_editable(db, unit)
        except ValueError:
            historical = True
        if unit.sample_photos_json:
            historical = True
    return rows, units, historical


def correct_unworked_scope(db, package, old, rows):
    """无质量／交付结果的一对一纠错保留行号、取件及实物事实，不复制数。"""
    from . import service

    units = {r.unit_id for r in old if r.unit_id}
    if len(old) == len(rows) == 1:
        row, source = old[0], rows[0]
        identity = (row.order_sn, row.item_id, row.sku)
        if identity != (source["order_sn"], source["item_id"], source["sku"]):
            row.unit_id = None
            for key in ("order_sn", "item_id", "sku", "product_name", "supplier_name",
                        "supplier_id", "plan_sn", "wid", "warehouse_name"):
                setattr(row, key, source.get(key))
            row.quantity_expected = int(source.get("quantity_expected") or 0)
    else:
        
        for row in old:
            db.delete(row)
        db.flush()
        service._add_snapshot_rows(db, package, rows)
    db.flush()
    for uid in units:
        unit = db.get(WarehouseQcUnit, uid)
        remaining = db.query(WarehouseQcItem).filter_by(unit_id=uid).order_by(WarehouseQcItem.id).all()
        if not remaining:
            db.delete(unit)
        else:
            warehouses = [r for r in remaining if r.wid is not None]
            unit.children_ready_at = None
            unit.wid = warehouses[0].wid if warehouses else None
            unit.warehouse_name = warehouses[0].warehouse_name if warehouses else None
            unit.warehouse_mixed = len({r.wid for r in warehouses}) > 1
    db.flush()
    return service.ensure_units(db, package.id, scope_change=True)


def prepare_later_arrival_items(db, source_unit, purchase_items, user, package_id=None):
    """同号确实新来的商品可按新采购身份另开作业，不借原批的合格结论。"""
    from . import service
    from .combo_source import resolve_combo
    from purchase_warehouse.receiving import procurement_links
    from purchase_warehouse.receiving.models import WarehousePackage

    if not purchase_items:
        return []
    source_ids = {pid for pid, in db.query(WarehouseQcItem.package_id)
                  .filter_by(unit_id=source_unit.id) if pid is not None}
    if package_id is None:
        if len(source_ids) != 1:
            raise ValueError("原质检涉及多箱或箱身份缺失，请从本次实物对应的原箱打开，不会猜第一箱")
        package_id = next(iter(source_ids))
    if package_id not in source_ids:
        raise ValueError("本次来货的原箱不属于所选质检，请从实际原箱打开")
    rows = procurement_links._selected_rows(purchase_items)
    resolved = []
    try:
        for row in rows:
            got = resolve_combo(row.get("plan_sn") or "", row["order_sn"])
            if not got or not (got.get("target_sku") or row.get("sku")):
                raise ValueError("采购货品的作业归属尚未核实")
            resolved.append((row, got))
    except Exception as exc:
        raise ValueError("采购作业资料暂未核实；请先保留本次实物，稍后补关联，不会套用旧货品") from exc
    package = (db.query(WarehousePackage).filter_by(id=package_id)
               .populate_existing().with_for_update().one_or_none())
    if package is None:
        raise ValueError("原箱不存在，请先保留本次实物并核对原记录")
    locks = {(source_unit.plan_sn or "", source_unit.target_sku or "")}
    locks.update((got.get("plan_sn") or row.get("plan_sn") or "",
                  got.get("target_sku") or row["sku"]) for row, got in resolved)
    for plan, target in sorted(locks):
        lock_round(db, plan, target)
    service._lock_unit(db, source_unit.id)
    prepared = []
    for source, got in resolved:
        last = (db.query(WarehouseQcItem.quantity_segment)
                .filter_by(package_id=package.id, order_sn=source["order_sn"], item_id=source["item_id"])
                .order_by(WarehouseQcItem.quantity_segment.desc()).first())
        row = WarehouseQcItem(package_id=package.id, logistics_no=package.logistics_no,
            quantity_segment=(last[0] if last else 0) + 1,
            quantity_expected=int(source.get("quantity_expected") or 0), status="待质检",
            **{key: source.get(key) for key in ("order_sn", "item_id", "sku", "product_name",
                "supplier_id", "supplier_name", "plan_sn", "wid", "warehouse_name")})
        db.add(row)
        db.flush()
        unit = service._upsert_unit(db, got, row)
        if unit is None:
            raise ValueError("本次货品的质检作业尚未核实，请先保留实物后补资料")
        row.unit_id = unit.id
        prepared.append(row)
    
    known = [dict(item) for order in (package.matched_orders_json or [])
             for item in order.get("selected_items", [])]
    if not procurement_links.has_explicit_scope(package):
        known = [{"order_sn": r.order_sn, "item_id": r.item_id, "sku": r.sku,
                  "product_name": r.product_name, "supplier_name": r.supplier_name}
                 for r in db.query(WarehouseQcItem).filter_by(package_id=package.id)
                 if r.order_sn and r.item_id is not None]
    by_identity = {(r["order_sn"], r["item_id"]): r for r in known}
    by_identity.update({(r["order_sn"], r["item_id"]): r for r in rows})
    previous_review = assignment_review(package)
    package.matched_orders_json = procurement_links._summaries(
        list(by_identity.values()), user, package.matched_orders_json)
    if previous_review:
        for order in package.matched_orders_json:
            order["assignment_review"] = previous_review
    package.match_status = "matched"
    db.flush()
    return prepared
