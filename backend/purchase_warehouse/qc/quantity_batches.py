"""采购商品数量事实。一次实收到货可分次检查，质检批完成不等于采购单完结。"""
from datetime import datetime
from copy import deepcopy
import hashlib
import json
import logging

from sqlalchemy import or_, text
from sqlalchemy.exc import DBAPIError

from .models import WarehouseQcItem, WarehouseQcUnit
from .quantity_models import (WarehouseGoodsArrival, WarehouseQcQuantityBatch,
                              WarehouseQcQuantityRequest)

logger = logging.getLogger(__name__)


class QuantityConflict(ValueError):
    """稳定请求号被不同内容占用或同次余货已交给另一批。"""


def _payload(value):
    if not hasattr(value, "model_dump"):
        return value
    data = value.model_dump(mode="json")
    
    for name in ("checked_scope", "expected_revision"):
        if data.get(name) is None and name not in value.model_fields_set:
            data.pop(name, None)
    for row, original in zip(data.get("rows", []), value.rows):
        for name in ("arrival_revision", "arrival_judgement", "judgement_revision"):
            if row.get(name) is None and name not in original.model_fields_set:
                row.pop(name, None)
    return data


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":")).encode()).hexdigest()


def available(db):
    """只允许缺表降级；SQL/连接错误不得伪装成没有数量事实。"""
    try:
        with db.begin_nested():
            db.query(WarehouseGoodsArrival.id).limit(0).all()
            db.query(WarehouseQcQuantityBatch.id).limit(0).all()
            db.query(WarehouseQcQuantityRequest.request_id).limit(0).all()
        return True
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return False
        raise


def _require(db):
    if not available(db):
        raise ValueError("商品数量功能尚未完成数据库升级，本次数量未保存，请联系管理员")


def lock_request(db, request_id):
    if request_id and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "qc-quantity-request:" + str(request_id)})


def _request(db, request_id):
    from . import quantity_operations as operations
    if operations.available(db):
        from .quantity_models import WarehouseQuantityOperation
        operation = db.get(WarehouseQuantityOperation, str(request_id))
        if operation:
            return operation
    receipt = db.get(WarehouseQcQuantityRequest, str(request_id))
    if receipt:
        return receipt
    return (db.query(WarehouseQcQuantityBatch).filter(or_(
        WarehouseQcQuantityBatch.request_id == str(request_id),
        WarehouseQcQuantityBatch.submit_request_id == str(request_id))).one_or_none())


def _check_request(batch, unit_id, data, *, continuation=False):
    if batch is None:
        return
    from .quantity_models import WarehouseQuantityOperation
    if isinstance(batch, WarehouseQuantityOperation):
        expected_operation = "continue" if continuation else "submit"
        if (batch.operation != expected_operation or batch.unit_id != unit_id
                or batch.payload_sha256 != _hash(data)):
            raise QuantityConflict("这个请求号已经用于不同操作，请核对原记录结果")
        return
    if isinstance(batch, WarehouseQcQuantityRequest):
        if (not continuation or batch.source_unit_id != unit_id
                or batch.payload_sha256 != _hash(data)):
            raise QuantityConflict("这个请求号已经用于不同的操作，请刷新核对；原操作不会再次登记")
        return
    original_unit = batch.source_unit_id if continuation else batch.unit_id
    saved_hash = batch.payload_sha256 if continuation else batch.submit_sha256
    saved_id = batch.request_id if continuation else batch.submit_request_id
    if original_unit != unit_id or saved_id != str(data["request_id"]) or saved_hash != _hash(data):
        raise QuantityConflict("这个请求号已经用于不同的操作，请刷新核对；原操作不会再次登记")


def _items(db, unit_id):
    return (db.query(WarehouseQcItem).filter_by(unit_id=unit_id)
            .order_by(WarehouseQcItem.id).all())


def _arrival_history(db, arrival_ids):
    history = {aid: [] for aid in arrival_ids}
    if not history:
        return history
    unit_ids = [uid for uid, in db.query(WarehouseQcItem.unit_id)
                .filter(WarehouseQcItem.arrival_fact_id.in_(arrival_ids)).distinct()]
    for batch in db.query(WarehouseQcQuantityBatch).filter(
            WarehouseQcQuantityBatch.unit_id.in_(unit_ids)).order_by(WarehouseQcQuantityBatch.id):
        if batch.kind == "recheck" or batch.submitted_at is None:
            continue
        for row in batch.rows_json:
            if row["arrival_id"] in history:
                history[row["arrival_id"]].append(row)
    return history


def _balance(arrival, history):
    known = sum(row["checked_quantity"] for row in history if row["checked_quantity"] is not None)
    unknown = any(row["checked_quantity"] is None for row in history)
    remaining = (max(arrival.received_quantity - known, 0)
                 if arrival.received_quantity is not None and not unknown else None)
    
    closed = (arrival.remainder_state == "done" if arrival.remainder_state is not None
              else bool(history and not history[-1]["partial"]))
    if arrival.is_void or arrival.remainder_disposition == "exception":
        closed = True
    return known, unknown, remaining, closed


def _completion_quantity(arrival, remaining):
    
    
    if arrival.remainder_state == "remaining" and remaining == 0:
        return None
    return remaining


def record_submission(db, unit, value, user):
    """在提交质检的同一事务内记录，不单独先保存数量。"""
    explicit = value is not None
    if not available(db):
        if explicit:
            _require(db)
        return
    data = _payload(value) if explicit else {"rows": [], "partial": False}
    from . import quantity_operations as operations
    enhanced = operations.available(db)
    request_id = data.get("request_id")
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    if request_id:
        duplicate = _request(db, request_id)
        _check_request(duplicate, unit.id, data)
        if duplicate:
            return
    if data.get("expected_revision") is not None and data["expected_revision"] != (batch.revision if batch else 0):
        raise QuantityConflict("本批资料已经更新，请保留输入并重新核对当前记录")
    if batch and batch.submitted_at:
        if explicit:
            raise QuantityConflict("这批已经提交，请使用原请求重试；后续来货请另开本次检查")
        return
    rows = _items(db, unit.id)
    if enhanced:
        operations.lock_facts(db, rows)
        if {r.id for r in rows}.intersection(operations.row_closed_ids(db)):
            raise QuantityConflict("本范围含已收尾事项，请只选择仍需处理的实际货品；原收尾记录保留")
    before = operations.snapshot(db, rows, batch) if enhanced else None
    selected = {row.id: row for row in rows}
    supplied = {row["qc_item_id"]: row for row in data["rows"]}
    if len(supplied) != len(data["rows"]) or not set(supplied).issubset(selected):
        raise ValueError("数量明细不属于本次质检范围，请刷新核对")
    if enhanced:
        supplied = operations.judgement_entries(rows, supplied)
    if batch is None:
        batch = WarehouseQcQuantityBatch(unit_id=unit.id, kind="initial", rows_json=[],
            created_at=datetime.now(), created_by=user.id,
            created_by_name=getattr(user, "full_name", None) or getattr(user, "username", ""))
        db.add(batch)
    facts = []
    dirty_keys = {(r.order_sn, r.item_id) for r in rows
                  if supplied.get(r.id, {}).get("arrival_judgement") is not None}
    reset_keys = set()
    for row in rows:
        if not row.order_sn or row.item_id is None or not row.sku:
            if explicit:
                raise ValueError("本次货品缺少采购明细身份，请先核对采购关联")
            continue
        entry = supplied.get(row.id, {})
        arrival = (db.query(WarehouseGoodsArrival).filter_by(id=row.arrival_fact_id)
                   .with_for_update().one_or_none()) if row.arrival_fact_id else None
        if arrival is None:
            arrival = WarehouseGoodsArrival(origin_qc_item_id=row.id, package_id=row.package_id,
                order_sn=row.order_sn, item_id=row.item_id, sku=row.sku, product_name=row.product_name,
                received_quantity=entry.get("received_quantity"), created_at=datetime.now(),
                created_by=user.id, created_by_name=getattr(user, "full_name", None))
            db.add(arrival)
            db.flush()
            row.arrival_fact_id = arrival.id
            key = (row.order_sn, row.item_id)
            if enhanced and key not in dirty_keys and key not in reset_keys:
                operations.set_judgement(db, arrival, "unknown", user)
                reset_keys.add(key)
        elif entry.get("received_quantity") is not None:
            if arrival.received_quantity not in (None, entry["received_quantity"]):
                raise ValueError("本次来货数量已经记录，续检不能再次增加或覆盖原实收")
            arrival.received_quantity = entry["received_quantity"]
        if arrival.is_void or arrival.remainder_disposition == "exception":
            raise QuantityConflict("该范围已撤销或转异常；请先从原记录明确恢复，不重复登记实物")
        if enhanced and entry.get("arrival_judgement") is not None:
            if entry.get("judgement_revision") is None:
                raise QuantityConflict("请读取当前到货判断后再保存，避免覆盖其他批的判断")
            operations.set_judgement(db, arrival, entry["arrival_judgement"], user,
                expected_revision=entry["judgement_revision"])
        history = _arrival_history(db, [arrival.id])[arrival.id]
        _known, _unknown, remaining, closed = _balance(arrival, history)
        recheck = batch.kind == "recheck"
        if closed and not recheck:
            raise QuantityConflict("这次来货已经检查完；若是新到实物，请选择登记后到货")
        checked = entry.get("checked_quantity")
        chosen_scope = data.get("checked_scope")
        partial = chosen_scope == "remaining" if chosen_scope is not None else data["partial"]
        if checked is None and not partial and not recheck:
            checked = _completion_quantity(arrival, remaining)
        if checked is not None and remaining is not None and checked > remaining and not recheck:
            raise ValueError("本批检查覆盖数量不能大于这次来货的已知未检数量")
        if chosen_scope is None and not recheck and remaining is not None and checked is not None:
            
            partial = checked < remaining
        arrival.remainder_state = "remaining" if partial else "done"
        arrival.revision += 1
        facts.append({"qc_item_id": row.id, "arrival_id": arrival.id,
                      "checked_quantity": checked, "partial": partial})
    batch.rows_json = facts
    batch.submit_request_id = str(request_id) if request_id else None
    batch.submit_sha256 = _hash(data) if request_id else None
    batch.submitted_at = datetime.now()
    batch.checked_scope = data.get("checked_scope") or ("remaining" if data["partial"] else "done")
    batch.revision = (batch.revision or 1) + 1
    db.flush()
    if enhanced and request_id:
        from .quantity_models import WarehouseQuantityOperation
        db.add(WarehouseQuantityOperation(request_id=str(request_id), payload_sha256=_hash(data),
            operation="submit", unit_id=unit.id, before_json=before,
            after_json=operations.snapshot(db, rows, batch), receipt_json={"item_ids": [r.id for r in rows]},
            actor_id=user.id, actor_name=getattr(user, "full_name", None), created_at=datetime.now()))
        db.flush()


def validate_repeat(db, unit_id, value):
    if value is None:
        return
    _require(db)
    data = _payload(value)
    batch = _request(db, data["request_id"])
    _check_request(batch, unit_id, data)
    if batch is None:
        raise QuantityConflict("这批已经提交，不能用新请求覆盖原结果；请查看原记录或登记后到货")


def context(db, unit, rows=None):
    rows = _items(db, unit.id) if rows is None else rows
    if not available(db):
        return {"available": False, "rows": [], "submitted": False,
                "can_continue": False, "can_add_arrival": False, "can_recheck": False}
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    ids = {r.arrival_fact_id for r in rows if r.arrival_fact_id}
    arrivals = {r.id: r for r in db.query(WarehouseGoodsArrival).filter(WarehouseGoodsArrival.id.in_(ids))}
    history = _arrival_history(db, ids)
    from . import quantity_operations as operations
    current_judgements = operations.current_judgements(db,
        {(a.order_sn, a.item_id) for a in arrivals.values() if a.order_sn and a.item_id is not None}
        | {(r.order_sn, r.item_id) for r in rows if r.order_sn and r.item_id is not None})
    current = {r["qc_item_id"]: r for r in batch.rows_json} if batch else {}
    draft = {r["qc_item_id"]: r for r in (batch.draft_json or {}).get("rows", [])} if batch else {}
    erp_closed_ids = set((batch.draft_json or {}).get("erp_handled_item_ids", [])) if batch else set()
    result, continuable = [], False
    for row in rows:
        arrival = arrivals.get(row.arrival_fact_id)
        fact = current.get(row.id, {})
        remaining, closed = None, False
        completion_unknown = False
        if arrival:
            _known, _unknown, remaining, closed = _balance(arrival, history[arrival.id])
            completion_unknown = (_completion_quantity(arrival, remaining) is None
                                  and (remaining == 0 or bool(history[arrival.id])))
        has_remaining = bool(arrival and not closed and (arrival.remainder_state == "remaining"
            or remaining is None or remaining > 0))
        continuable = continuable or has_remaining
        judgement = current_judgements.get((arrival.order_sn, arrival.item_id) if arrival
                                           else (row.order_sn, row.item_id))
        result.append({"qc_item_id": row.id, "arrival_id": row.arrival_fact_id,
            "order_sn": row.order_sn, "item_id": row.item_id, "sku": row.sku,
            "product_name": row.product_name, "unit_label": "采购单位",
            "received_quantity": arrival.received_quantity if arrival else None,
            "checked_quantity": fact.get("checked_quantity"), "partial": fact.get("partial", False),
            "draft_checked_quantity": draft.get(row.id, {}).get("checked_quantity") if not batch or not batch.submitted_at else None,
            "remaining_quantity": None if completion_unknown else remaining,
            "completion_quantity_unknown": completion_unknown, "can_continue": has_remaining,
            "quantity_segment": row.quantity_segment,
            "work_closed": ("void_arrival" if arrival and arrival.is_void else
                "erp_handled" if row.id in erp_closed_ids else batch.work_closed if batch else None),
            "arrival_revision": arrival.revision if arrival else None,
            "arrival_judgement": judgement.judgement if judgement and arrival else "unknown",
            "judgement_revision": judgement.revision if judgement else 0,
            "voided": bool(arrival and arrival.is_void),
            "exception_stopped": bool(arrival and arrival.remainder_disposition == "exception"),
            "assignment_status": arrival.assignment_status if arrival else "confirmed",
            "current_assignment": ({"order_sn": arrival.order_sn, "item_id": arrival.item_id,
                "sku": arrival.sku} if arrival else None)})
    terminal = unit.status in ("质检完成", "待运营确认", "已终止")
    voided = bool(result) and all(r["voided"] for r in result)
    explicitly_restored = any(a.disposition_unit_id is not None
        and a.remainder_disposition == "available" and a.remainder_state == "remaining"
        for a in arrivals.values())
    stopped = any(r["exception_stopped"] for r in result) or (unit.status == "已终止" and not explicitly_restored)
    erp_handled = bool(batch and batch.work_closed == "erp_handled")
    from . import arrival_scope
    closed_rows = [r for r in rows if r.id in erp_closed_ids
                   or (arrivals.get(r.arrival_fact_id) and arrivals[r.arrival_fact_id].is_void)]
    mixed_closed_history = (bool(closed_rows) and len(closed_rows) < len(rows)
                           and any(arrival_scope.worked(r) for r in closed_rows))
    recovery = {"voided": voided, "exception_stopped": stopped, "erp_handled": erp_handled,
        "can_restore_remaining": bool(rows) and not stopped and not voided,
        "can_finish_remaining": bool(continuable and (terminal or batch and batch.kind == "remaining")), "can_restore_exception": stopped,
        "can_void_arrival": any(not r["voided"] and r["arrival_id"] for r in result),
        "can_restore_arrival": any(r["voided"] for r in result),
        "can_mark_erp_handled": bool(rows) and not erp_handled,
        "can_undo_erp_handled": erp_handled or bool(erp_closed_ids)}
    if unit.status == "已终止":
        from purchase_warehouse.exception_center.workflow import has_round_confirmation
        if has_round_confirmation(db, unit.id, rows):
            recovery["can_restore_exception"] = False
            recovery["exception_workflow_required"] = True
    return {"available": True, "rows": result, "revision": batch.revision if batch else 0,
            "submission_blocked_reason": ("本范围中已收尾的货品已有正式作业，不能拆改原检查身份；请先核对误标并撤销，或按实际在领星处理完当前完整环节后收尾"
                                          if mixed_closed_history else None),
            "checked_scope": batch.checked_scope if batch else None,
            "recovery": recovery, "work_closed": batch.work_closed if batch else None,
            "submitted": bool(batch and batch.submitted_at),
            "kind": batch.kind if batch else "initial",
            "can_continue": bool(terminal and (unit.status != "已终止" or explicitly_restored)
                                 and continuable and not erp_handled),
            "can_add_arrival": terminal and any(
                r.order_sn and r.item_id is not None and r.sku for r in rows),
            "can_recheck": False}


def _response(db, unit, *, existing=False):
    from .service import _item_brief
    rows = _items(db, unit.id)
    return {"unit_id": unit.id, "existing": existing,
            "items": [_item_brief(r, unit_status=unit.status, unit_kind=unit.kind,
                unit_target_sku=unit.target_sku) for r in rows],
            "quantity_batch": context(db, unit, rows),
            "goods_progress": goods_progress(db, {r.order_sn for r in rows if r.order_sn})}


def request_status(db, unit_id, request_id):
    _require(db)
    batch = _request(db, request_id)
    if batch is None:
        return {"found": False}
    from .quantity_models import WarehouseQuantityOperation
    if isinstance(batch, WarehouseQuantityOperation):
        if batch.unit_id != unit_id:
            raise QuantityConflict("请求号不属于当前原记录")
        from .quantity_operations import operation_response
        result = operation_response(db, batch)
        target = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=result.get("unit_id")).one_or_none()
        return {"found": True, "submitted": bool(target and target.submitted_at), **result}
    if unit_id not in (batch.unit_id, batch.source_unit_id):
        raise QuantityConflict("请求号不属于这次质检")
    unit = db.get(WarehouseQcUnit, batch.unit_id)
    current = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    return {"found": True, "submitted": bool(current and current.submitted_at),
            **_response(db, unit, existing=True)}


def continue_batch(db, unit_id, value, user):
    """只显式操作创建新批；扫码/读取永远不调用这里。"""
    from . import procurement, service
    _require(db)
    data = _payload(value)
    lock_request(db, data["request_id"])
    duplicate = _request(db, data["request_id"])
    _check_request(duplicate, unit_id, data, continuation=True)
    if duplicate:
        from .quantity_models import WarehouseQuantityOperation
        if isinstance(duplicate, WarehouseQuantityOperation):
            from .quantity_operations import operation_response
            return operation_response(db, duplicate)
        return _response(db, db.get(WarehouseQcUnit, duplicate.unit_id), existing=True)
    if data.get("purchase_items"):
        return _continue_new_goods(db, unit_id, data, user)
    identity = db.get(WarehouseQcUnit, unit_id)
    if identity is None:
        raise ValueError("原质检不存在")
    
    from purchase_warehouse.receiving.models import WarehousePackage
    package_ids = sorted({r.package_id for r in _items(db, unit_id) if r.package_id})
    if package_ids:
        packages = list(db.query(WarehousePackage).filter(WarehousePackage.id.in_(package_ids))
                        .order_by(WarehousePackage.id).with_for_update())
        if any(p.registration_cancelled_at for p in packages):
            raise ValueError("原收货登记已撤销，请先恢复原记录，不从撤销记录继续作业")
    procurement.lock_round(db, identity.plan_sn, identity.target_sku)
    original = service._lock_unit(db, unit_id)
    if original is None:
        raise ValueError("原质检不存在")
    if original.status not in ("质检完成", "待运营确认", "已终止"):
        raise ValueError("先提交当前这批，后续货品再另开本次检查")
    rows = _items(db, original.id)
    wanted = data.get("source_item_ids")
    if wanted is None:
        if len(rows) != 1:
            raise ValueError("请逐项选择这次实际拿到的采购商品")
        wanted = [rows[0].id]
    selected = [r for r in rows if r.id in wanted]
    if not selected or len({r.id for r in selected}) != len(wanted):
        raise ValueError("所选货品不属于原质检")
    if any(not r.order_sn or r.item_id is None or not r.sku for r in selected):
        raise ValueError("所选货品缺少完整采购明细身份，请先核对采购关联；本次未登记新到货")
    supplied = {r["qc_item_id"]: r for r in data["rows"]}
    if len(supplied) != len(data["rows"]) or not set(supplied).issubset(wanted):
        raise ValueError("来货数量与所选货品范围不一致")
    if any(r.get("checked_quantity") is not None for r in data["rows"]):
        raise ValueError("开本次检查只登记来货；检查覆盖数量请在提交质检时填写")
    kind = data["kind"]
    if kind == "recheck":
        raise ValueError("请按原质检记录复核，不作为新到货登记；本次不会新增可上板或入库的作业")
    if procurement.pending_review(db, original.id):
        raise ValueError("原采购归属正在核对；新来货请明确选择本次真实采购货品，不沿用旧归属")
    if kind != "arrival" and any(r.get("received_quantity") is not None for r in data["rows"]):
        raise ValueError("原来货续检或复检不能再登记实收到货数量")
    
    from . import quantity_operations as operations
    if operations.available(db):
        operations.lock_facts(db, selected)
    for row in selected:
        if kind == "arrival":
            continue
        if not row.arrival_fact_id:
            raise ValueError("这条历史质检没有商品到货范围，不能推算余货；请按实际新到货登记")
        arrival = (db.query(WarehouseGoodsArrival).filter_by(id=row.arrival_fact_id)
                   .with_for_update().one())
        if arrival.is_void or arrival.remainder_disposition == "exception":
            raise QuantityConflict("该原余货已经撤销或转异常，请先从原记录明确恢复相应范围")
        if original.status == "已终止" and (arrival.remainder_state != "remaining"
                                             or arrival.disposition_unit_id is None):
            raise ValueError("原批已结束并转异常，请先明确恢复对应原余货，不通过旧入口绕回")
        if kind == "remaining":
            history = _arrival_history(db, [arrival.id])[arrival.id]
            _k, _u, remaining, closed = _balance(arrival, history)
            if closed or (remaining == 0 and arrival.remainder_state != "remaining"):
                raise QuantityConflict("原来货已检查完，不能再次把它登记成余货")
            draft = (db.query(WarehouseQcItem).join(WarehouseQcUnit,
                     WarehouseQcUnit.id == WarehouseQcItem.unit_id)
                     .filter(WarehouseQcItem.arrival_fact_id == arrival.id,
                         WarehouseQcUnit.status.notin_(("质检完成", "待运营确认", "已终止")))
                     .first())
            if draft:
                raise QuantityConflict("原余货已有进行中的检查，请继续打开该批")
    latest = (db.query(WarehouseQcUnit).filter_by(
        plan_sn=original.plan_sn, target_sku=original.target_sku)
        .order_by(WarehouseQcUnit.inspection_round.desc()).first())
    copy_fields = ("kind", "target_sku", "target_product_name", "plan_sn", "plan_creator",
        "plan_purchaser", "plan_remark", "plan_source", "ptp_sn", "ptp_id", "plan_sync_time",
        "combo_children_json",
        "wid", "warehouse_name", "warehouse_mixed", "package_material", "package_material_qty",
        "package_method", "package_spec", "assembly_note", "length_cm", "width_cm",
        "height_cm", "weight_g", "grade", "sample_photos_json", "package_materials_json",
        "special_packings_json", "special_cases_json")
    from . import arrival_scope
    pending_batch = (db.query(WarehouseQcQuantityBatch).filter_by(unit_id=latest.id).one_or_none()
                     if latest else None)
    if (kind != "recheck" and latest and latest.id != original.id
            and not arrival_scope.fixed(latest)
            and not operations.work_finished(db, latest.id)
            and pending_batch is not None and pending_batch.kind != "recheck"
            and pending_batch.source_unit_id == original.id):
        unit = latest
    else:
        unit = WarehouseQcUnit(**{k: deepcopy(getattr(original, k)) for k in copy_fields},
            inspection_round=(latest.inspection_round if latest else 0) + 1, status="待质检")
        db.add(unit)
        db.flush()
    facts = []
    for source in selected:
        
        last = (db.query(WarehouseQcItem.quantity_segment).filter_by(package_id=source.package_id,
            order_sn=source.order_sn, item_id=source.item_id)
            .order_by(WarehouseQcItem.quantity_segment.desc()).first())
        fields = ("package_id", "logistics_no", "order_sn", "item_id", "sku", "product_name",
            "supplier_name", "supplier_id", "plan_sn", "wid", "warehouse_name", "quantity_expected")
        row = WarehouseQcItem(**{k: getattr(source, k) for k in fields}, unit_id=unit.id,
            status="待质检", quantity_segment=(last[0] if last else 0) + 1)
        if kind != "arrival":
            row.arrival_fact_id = source.arrival_fact_id
            row.picked_at, row.picked_by, row.picked_by_name = (
                source.picked_at, source.picked_by, source.picked_by_name)
        db.add(row)
        db.flush()
        if kind == "arrival":
            arrival = WarehouseGoodsArrival(origin_qc_item_id=row.id, package_id=row.package_id,
                order_sn=row.order_sn, item_id=row.item_id, sku=row.sku, product_name=row.product_name,
                received_quantity=supplied.get(source.id, {}).get("received_quantity"),
                created_at=datetime.now(), created_by=user.id,
                created_by_name=getattr(user, "full_name", None))
            db.add(arrival)
            db.flush()
            row.arrival_fact_id = arrival.id
            from . import quantity_operations as operations
            if operations.available(db):
                operations.set_judgement(db, arrival, "unknown", user)
        facts.append({"qc_item_id": row.id, "arrival_id": row.arrival_fact_id,
                      "checked_quantity": None, "partial": False})
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    if batch:
        batch.rows_json = list(batch.rows_json) + facts
    else:
        batch = WarehouseQcQuantityBatch(unit_id=unit.id, source_unit_id=original.id, kind=kind,
            request_id=str(data["request_id"]), payload_sha256=_hash(data), rows_json=facts,
            created_at=datetime.now(), created_by=user.id, created_by_name=getattr(user, "full_name", None))
        db.add(batch)
    db.add(WarehouseQcQuantityRequest(request_id=str(data["request_id"]), source_unit_id=original.id,
        unit_id=unit.id, payload_sha256=_hash(data), created_at=datetime.now()))
    db.flush()
    _audit_continuation(db, original.id, data, [f["qc_item_id"] for f in facts], user)
    return _response(db, unit)


def _audit_continuation(db, source_unit_id, data, item_ids, user):
    from . import quantity_operations as operations
    if not operations.available(db):
        return
    from .quantity_models import WarehouseQuantityOperation
    db.add(WarehouseQuantityOperation(request_id=str(data["request_id"]), payload_sha256=_hash(data),
        operation="continue", unit_id=source_unit_id, before_json={}, after_json={"created_item_ids": item_ids},
        receipt_json={"item_ids": item_ids}, actor_id=user.id,
        actor_name=getattr(user, "full_name", None), created_at=datetime.now()))
    db.flush()


def _continue_new_goods(db, unit_id, data, user):
    from . import procurement, quantity_operations as operations
    operations._require(db)
    if data["kind"] != "arrival":
        raise ValueError("新采购货品只用于实际后到货；原余货不新增采购实物")
    source = db.get(WarehouseQcUnit, unit_id)
    if source is None:
        raise ValueError("原记录不存在")
    original_rows = {r.id: r for r in _items(db, unit_id)}
    source_ids = data.get("source_item_ids") or []
    if len(set(source_ids)) != len(source_ids) or not set(source_ids).issubset(original_rows):
        raise ValueError("所选旧货品不属于原记录，请核对本次实际采购范围")
    wanted = {(r["order_sn"], r["item_id"]): dict(r) for r in data["purchase_items"]}
    numbers = {}
    for row in data.get("rows", []):
        origin = original_rows.get(row["qc_item_id"])
        if origin is None or origin.id not in source_ids:
            raise ValueError("来货数量不属于这次所选货品")
        numbers[(origin.order_sn, origin.item_id)] = row.get("received_quantity")
    for rid in source_ids:
        row = original_rows[rid]
        wanted.setdefault((row.order_sn, row.item_id), {"order_sn": row.order_sn, "item_id": row.item_id})
    for key, item in wanted.items():
        if item.get("received_quantity") is not None:
            numbers[key] = item["received_quantity"]
    prepared = procurement.prepare_later_arrival_items(db, source,
        [{"order_sn": r["order_sn"], "item_id": r["item_id"]} for r in wanted.values()], user,
        package_id=data.get("package_id"))
    if source.status not in ("质检完成", "待运营确认", "已终止"):
        raise ValueError("当前原批尚未提交；新来货先保留在原箱，再确认本次实际货品范围")
    for row in prepared:
        arrival = operations.ensure_arrival(db, row, user)
        arrival.received_quantity = numbers.get((row.order_sn, row.item_id))
        unit = db.get(WarehouseQcUnit, row.unit_id)
        batch = operations._batch(db, unit)
        batch.kind, batch.source_unit_id = "arrival", unit_id
        batch.rows_json = list(batch.rows_json) + [{"qc_item_id": row.id,
            "arrival_id": row.arrival_fact_id, "checked_quantity": None, "partial": False}]
    db.flush()
    _audit_continuation(db, unit_id, data, [r.id for r in prepared], user)
    from .quantity_models import WarehouseQuantityOperation
    event = db.get(WarehouseQuantityOperation, str(data["request_id"]))
    return operations.operation_response(db, event, existing=False)


def goods_progress(db, order_sns, *, purchase_lookup=None):
    """收货/质检共用逐采购明细读模型；绝不SUM包裹里的采购快照。"""
    wanted = sorted(sn for sn in set(order_sns) if sn)
    if not wanted or not available(db):
        return []
    items = (db.query(WarehouseQcItem).filter(WarehouseQcItem.order_sn.in_(wanted))
             .order_by(WarehouseQcItem.id).all())
    arrivals = db.query(WarehouseGoodsArrival).filter(or_(WarehouseGoodsArrival.order_sn.in_(wanted),
        WarehouseGoodsArrival.origin_qc_item_id.in_([r.id for r in items]))).all()
    arrival_by_id = {a.id: a for a in arrivals}
    unit_ids = {r.unit_id for r in items if r.unit_id}
    unit_ids.update(uid for uid, in db.query(WarehouseQcItem.unit_id).filter(
        WarehouseQcItem.arrival_fact_id.in_(arrival_by_id)) if uid)
    batches = db.query(WarehouseQcQuantityBatch).filter(WarehouseQcQuantityBatch.unit_id.in_(unit_ids)).all()
    targets = {}
    try:
        from .source import fetch_quantity_targets
        targets = (purchase_lookup or fetch_quantity_targets)(wanted)
    except Exception:
        logger.warning("qc.quantity.purchase_source_unavailable orders=%s", len(wanted))
    by_key = {}
    rechecks = {b.unit_id for b in batches if b.kind == "recheck"}
    exception_ids = set()
    from . import procurement
    from purchase_warehouse.receiving.models import WarehousePackage
    packages = {p.id: p for p in db.query(WarehousePackage).filter(
        WarehousePackage.id.in_({r.package_id for r in items if r.package_id}))}
    for row in items:
        key = (row.order_sn, row.item_id)
        
        if key not in by_key:
            target = targets.get(key)
            by_key[key] = {"order_sn": row.order_sn, "item_id": row.item_id, "sku": row.sku,
                "product_name": row.product_name, "unit_label": "采购单位",
                "purchase_quantity": target["quantity"] if target else row.quantity_expected,
                "purchase_quantity_source": "current_erp" if target else "snapshot",
                "purchase_quantity_at": str(row.created_at) if not target else None,
                "purchase_quantity_lookup_at": target.get("lookup_at") if target else None,
                "received_known_quantity": 0, "unrecorded_arrivals": 0,
                "checked_known_quantity": 0, "unrecorded_batches": 0,
                "exception_quantity": 0, "_arrival_ids": set(), "_legacy": set()}
        entry = by_key[key]
        if row.arrival_fact_id is None:
            package = packages.get(row.package_id)
            selected = procurement.selected_items(package) if package else None
            if selected is None or key in selected:
                entry["_legacy"].add(row.package_id or ("row", row.id))
        elif row.arrival_fact_id in arrival_by_id and arrival_by_id[row.arrival_fact_id].assignment_status != "confirmed":
            entry["_legacy"].add("assignment_unverified")
            entry["_assignment_unknown"] = True
        
        if (row.exception_quantity is not None and row.unit_id not in rechecks
                and (row.id, row.exception_id) not in exception_ids):
            entry["exception_quantity"] += int(row.exception_quantity)
            if row.exception_id is not None:
                exception_ids.add((row.id, row.exception_id))
    for key, target in targets.items():
        if key not in by_key:
            by_key[key] = {"order_sn": key[0], "item_id": key[1], "sku": target.get("sku"),
                "product_name": target.get("product_name"), "unit_label": "采购单位",
                "purchase_quantity": target["quantity"], "purchase_quantity_source": "current_erp",
                "purchase_quantity_at": None, "purchase_quantity_lookup_at": target.get("lookup_at"),
                "received_known_quantity": 0,
                "unrecorded_arrivals": 0, "checked_known_quantity": 0,
                "unrecorded_batches": 0, "exception_quantity": 0,
                "_arrival_ids": set(), "_legacy": {"unconfirmed_purchase_scope"}}
    for arrival in arrivals:
        if arrival.is_void or arrival.assignment_status != "confirmed" or arrival.order_sn not in wanted:
            continue
        entry = by_key.get((arrival.order_sn, arrival.item_id))
        if not entry:
            continue
        entry["_legacy"].discard("unconfirmed_purchase_scope")
        entry["_arrival_ids"].add(arrival.id)
        if arrival.received_quantity is None:
            entry["unrecorded_arrivals"] += 1
        else:
            entry["received_known_quantity"] += arrival.received_quantity
    item_keys = {r.id: (r.order_sn, r.item_id) for r in items}
    for batch in batches:
        if not batch.submitted_at or batch.kind == "recheck":
            continue
        for row in batch.rows_json:
            arrival = arrival_by_id.get(row["arrival_id"])
            if arrival and (arrival.is_void or arrival.assignment_status != "confirmed"):
                continue
            entry = by_key.get((arrival.order_sn, arrival.item_id) if arrival else item_keys.get(row["qc_item_id"]))
            if entry:
                if row["checked_quantity"] is None:
                    entry["unrecorded_batches"] += 1
                else:
                    entry["checked_known_quantity"] += row["checked_quantity"]
    from .quantity_operations import current_judgements
    judgements = current_judgements(db, set(by_key))
    for key, entry in by_key.items():
        unknown_scope = bool(entry.pop("_legacy"))
        entry["received_scope_confirmed"] = not unknown_scope
        entry["quantity_note"] = "本采购商品尚有未确认的实收范围" if unknown_scope else None
        entry.pop("_arrival_ids")
        entry["received_quantity"] = (None if entry["unrecorded_arrivals"] or unknown_scope
                                      else entry["received_known_quantity"])
        
        legacy_batches = {r.unit_id for r in items if r.order_sn == entry["order_sn"]
            and r.item_id == entry["item_id"] and r.arrival_fact_id is None
            and r.status not in ("待质检", "质检中")}
        entry["unrecorded_batches"] += len(legacy_batches)
        legacy_unknown = bool(legacy_batches) or bool(entry.pop("_assignment_unknown", False))
        entry["checked_quantity"] = (None if entry["unrecorded_batches"] or legacy_unknown
                                     else entry["checked_known_quantity"])
        received, checked = entry["received_quantity"], entry["checked_quantity"]
        entry["pending_quantity"] = max(received - checked, 0) if received is not None and checked is not None else None
        entry["not_arrived_quantity"] = max(entry["purchase_quantity"] - received, 0) if received is not None and entry["purchase_quantity"] is not None else None
        judgement = judgements.get(key)
        entry["arrival_judgement"] = judgement.judgement if judgement else "unknown"
        entry["judgement_revision"] = judgement.revision if judgement else 0
        entry["quantity_conflict"] = bool(
            (received is not None and checked is not None and checked > received)
            or (entry["arrival_judgement"] == "likely_complete" and (entry["not_arrived_quantity"] or 0) > 0))
    return list(by_key.values())


def handoff_for_units(db, units):
    """打印交接只用该批已记录覆盖；组合子件不折算成品套数。批量读取。"""
    if not units or not available(db):
        return {}
    by_id = {u.id: u for u in units}
    batches = db.query(WarehouseQcQuantityBatch).filter(
        WarehouseQcQuantityBatch.unit_id.in_(by_id),
        WarehouseQcQuantityBatch.submitted_at.isnot(None)).all()
    if not batches:
        return {}
    items = {r.id: r for r in db.query(WarehouseQcItem).filter(
        WarehouseQcItem.unit_id.in_([b.unit_id for b in batches]))}
    result = {}
    for batch in batches:
        rows = []
        for fact in batch.rows_json:
            item = items.get(fact["qc_item_id"])
            if item:
                rows.append({"qc_item_id": item.id, "order_sn": item.order_sn,
                    "item_id": item.item_id, "sku": item.sku,
                    "checked_quantity": fact["checked_quantity"], "unit_label": "采购单位"})
        result[batch.unit_id] = {"rows": rows,
            "single_quantity": (rows[0]["checked_quantity"] if len(rows) == 1
                                and by_id[batch.unit_id].kind == "single" else None)}
    return result
