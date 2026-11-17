"""以已有质检单元保存本次实际作业范围；未检明细留在独立待检单元。"""
from copy import deepcopy

from .models import WarehouseQcItem, WarehouseQcUnit


def fixed(unit):
    return unit.status != "待质检" or bool(unit.board_no) or bool(unit.lingxing_json) or any(
        getattr(unit, key) is not None for key in (
            "qc_started_at", "qc_at", "review_at", "review_msg_id", "board_loaded_at",
            "board_unloaded_at", "label_printed_at", "tag_printed_at"))


def worked(row):
    
    return row.status != "待质检" or any(getattr(row, key) is not None for key in (
        "quantity_actual", "qc_at", "qc_user_id"))


def rows(db, unit_id):
    return (db.query(WarehouseQcItem).filter_by(unit_id=unit_id)
            .order_by(WarehouseQcItem.id).populate_existing().all())


def _warehouse(unit, items):
    known = [row for row in items if row.wid is not None]
    unit.wid = known[0].wid if known else None
    unit.warehouse_name = known[0].warehouse_name if known else None
    unit.warehouse_mixed = len({row.wid for row in known}) > 1
    unit.children_ready_at = None


def _leave_pending(db, unit, remaining):
    """原单元留给本次已确认范围；未检行身份、预检与异常证据保持不变。"""
    from . import procurement

    procurement.lock_round(db, unit.plan_sn, unit.target_sku)
    latest = (db.query(WarehouseQcUnit.inspection_round)
              .filter_by(plan_sn=unit.plan_sn, target_sku=unit.target_sku)
              .order_by(WarehouseQcUnit.inspection_round.desc()).first())
    names = ("kind", "target_sku", "target_product_name", "plan_sn", "plan_creator",
             "plan_purchaser", "plan_remark", "ptp_sn", "ptp_id", "plan_source", "plan_sync_time")
    pending = WarehouseQcUnit(**{key: getattr(unit, key) for key in names},
        combo_children_json=deepcopy(unit.combo_children_json or []), status="待质检",
        inspection_round=(latest[0] or 1) + 1 if latest else 1)
    db.add(pending)
    db.flush()
    for row in remaining:
        row.unit_id = pending.id
    _warehouse(pending, remaining)
    db.flush()
    return pending


def partition(db, unit, selected_ids):
    members = rows(db, unit.id)
    ids = set(selected_ids)
    if (not ids or any(type(value) is not int or value <= 0 for value in selected_ids)
            or len(ids) != len(selected_ids) or not ids <= {row.id for row in members}):
        raise ValueError("本次质检范围已变化，请返回原箱重新核对")
    remaining = [row for row in members if row.id not in ids]
    if any(worked(row) for row in remaining):
        raise ValueError("未选货品已有正式作业，请核对本次质检范围")
    if remaining:
        _leave_pending(db, unit, remaining)
        _warehouse(unit, [row for row in members if row.id in ids])
    return [row for row in members if row.id in ids]


def _assert_combo_scope(unit, members, db=None):
    if unit.kind != "combo" or unit.plan_source != "ptp":
        return
    if db is not None:
        from .resupply_work import effective_children, assert_materials
        assert_materials(db, unit)
        children = effective_children(db, unit)
    else:
        children = unit.combo_children_json or []
    required = {child.get("sku") for child in children if not child.get("qualified_source")
                and (child.get("source") or ("purchased" if child.get("order_sns") else "stock"))
                == "purchased"}
    missing = required - {row.sku for row in members}
    if missing:
        raise ValueError("本次还缺子件：" + "、".join(sorted(str(sku) for sku in missing))
                         + "，请先预检等货，配套到齐后再开始质检")


def start(db, row, selected_ids=None):
    """已持有轮次及单元锁；开工固定范围，旧混合记录可显式核对未检候选。"""
    if selected_ids is not None and (not selected_ids or
            any(type(value) is not int or value <= 0 for value in selected_ids)
            or len(set(selected_ids)) != len(selected_ids)):
        raise ValueError("本次质检范围无效，请返回原箱重新核对")
    if not row.unit_id:
        if selected_ids is not None:
            raise ValueError("货品尚未建立质检单元，请稍后重试")
        return
    unit = db.get(WarehouseQcUnit, row.unit_id)
    members = rows(db, unit.id)
    if fixed(unit):
        
        legacy = (unit.status in ("待质检", "质检中", "运营驳回")
                  and any(not worked(item) for item in members)
                  and not unit.board_no and not unit.lingxing_json)
        if legacy and selected_ids is not None:
            if row.id not in selected_ids:
                raise ValueError("本次范围必须包含当前货品，请返回原箱核对")
            _assert_combo_scope(unit, [item for item in members if item.id in selected_ids], db)
            selected = partition(db, unit, selected_ids)
            for item in selected:
                if item.status == "待质检":
                    item.status = "质检中"
            return
        if selected_ids is not None and set(selected_ids) != {item.id for item in members}:
            raise ValueError("本次质检已开始或已交接，不能更改原作业范围")
        return
    if selected_ids is None:
        selected_ids = ([item.id for item in members] if unit.kind == "combo" else [row.id])
    if row.id not in selected_ids:
        raise ValueError("本次范围必须包含当前货品，请返回原箱核对")
    if not set(selected_ids) <= {item.id for item in members}:
        raise ValueError("本次质检范围已变化，请返回原箱重新核对")
    _assert_combo_scope(unit, [item for item in members if item.id in selected_ids], db)
    selected = partition(db, unit, selected_ids)
    for item in selected:
        if item.status == "待质检":
            item.status = "质检中"


def submission(db, unit):
    """旧客户端也不能把只有空白候选的其它箱随本次提交／通过完成。"""
    members = rows(db, unit.id)
    if not members:
        return []
    actual = [row for row in members if worked(row)]
    if _needs_confirmation(unit, members, actual):
        raise ValueError("原质检范围需重新核对，请撤回后勾选本次已检货品再提交"
                         if unit.status == "待运营确认" else
                         "原质检范围需重新核对，请勾选本次已检货品再提交")
    if not actual:
        if len(members) != 1:
            raise ValueError("请从当前箱开始质检，核对本次实际处理的货品")
        actual = members
    _assert_combo_scope(unit, actual, db)
    selected = partition(db, unit, [row.id for row in actual])
    for row in selected:
        if row.status == "待质检":
            row.status = "质检中"
    return selected


def _needs_confirmation(unit, members, actual):
    if not fixed(unit) or not actual or len(actual) == len(members):
        return False
    try:
        _assert_combo_scope(unit, actual)
    except ValueError:
        return True
    return False


def info(db, unit, members=None):
    members = rows(db, unit.id) if members is None else members
    actual = [row for row in members if worked(row)]
    scope = actual if fixed(unit) and actual else members
    return {"scope_fixed": fixed(unit), "scope_item_ids": [row.id for row in scope],
            "scope_needs_confirmation": _needs_confirmation(unit, members, actual),
            "start_scope_item_ids": [row.id for row in members if unit.kind == "combo"
                                     or worked(row) or row.precheck_at is not None],
            "pending_items": sum(row.status not in ("质检完成", "已终止") for row in members),
            "unchecked_items": sum(row.status == "待质检" for row in members),
            "actual_items": len(actual), "quantity_recorded": bool(members) and
            all(row.quantity_actual is not None for row in members)}
