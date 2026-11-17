"""PO 加急的范围、数量与生命周期。所有查询均按 PO + 采购 SKU 匹配。"""
from collections import defaultdict
from datetime import datetime
import hashlib
import logging

from sqlalchemy import or_, text

from . import source
from .models import WarehousePoUrgency

logger = logging.getLogger(__name__)


def lock_orders(db, order_sns):
    """与入库提交共用事务锁，防止标记基线与同时到达的入库重复/漏算。"""
    if db.get_bind().dialect.name == "postgresql":
        for sn in sorted(set(order_sns)):
            key = int.from_bytes(hashlib.sha256(("po-urgent:" + sn).encode()).digest()[:8],
                                 "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def inbound_totals(db, order_sns):
    """独立品读 PO 快照，组合品读已保存的采购子件展开，不拿主品件数冒充子件。"""
    from purchase_warehouse.inbound.models import WarehouseInboundRecord as Record
    from purchase_warehouse.qc.models import WarehouseQcItem as Item

    sns = set(order_sns)
    totals = defaultdict(int)
    if not sns:
        return totals
    units = db.query(Item.unit_id).filter(Item.order_sn.in_(sns), Item.unit_id.isnot(None))
    records = db.query(Record).filter(
        or_(Record.order_sn.in_(sns), Record.unit_id.in_(units))).all()
    for r in records:
        if r.kind == "combo":
            for child in (r.combo_json or {}).get("children", []):
                if child.get("order_sn") in sns and child.get("sku"):
                    totals[(child["order_sn"], child["sku"])] += (
                        int(child.get("good_num") or 0)
                        + int(r.bad_num or 0) * int(child.get("rate") or 1))
        elif r.order_sn in sns and r.sku:
            totals[(r.order_sn, r.sku)] += int(r.good_num or 0) + int(r.bad_num or 0)
        
    return totals


def group_items(rows):
    result = defaultdict(dict)
    for row in rows:
        sku = (row.get("sku") or "").strip()
        if not sku:
            continue
        target = result[row["order_sn"]].setdefault(sku, {
            "sku": sku, "product_name": row.get("product_name"),
            "quantity": 0, "erp_inbound": 0, "received": 0,
            "quantity_known": True,
        })
        qty = row.get("quantity_real")
        if qty is None or int(qty) < 0:
            target["quantity_known"] = False
        else:
            target["quantity"] += int(qty)
        target["erp_inbound"] += max(0, int(row.get("quantity_entry") or 0))
        target["received"] += max(0, int(row.get("quantity_receive") or 0))
    return result


def known_inbound_totals(db, order_sns, local_totals):
    """取消/结束后重新标记也保留已知入库量，不能因 ERP 同步滞后丢掉旧基线。"""
    result = dict(local_totals)
    if not order_sns:
        return result
    seen = set()
    flags = db.query(WarehousePoUrgency).filter(
        WarehousePoUrgency.order_sn.in_(order_sns)).order_by(WarehousePoUrgency.id.desc()).all()
    for flag in flags:
        for target in (flag.baseline_targets or
                       {t["sku"]: t for t in flag.targets}).values():
            key = (flag.order_sn, target["sku"])
            if key in seen:
                continue
            seen.add(key)
            entered = target["inbound_baseline"] + max(
                0, local_totals.get(key, 0) - target["local_baseline"])
            result[key] = max(result.get(key, 0), entered)
    return result


def describe(flag, totals):
    items = []
    for target in flag.targets:
        local = totals.get((flag.order_sn, target["sku"]), 0)
        entered = target["inbound_baseline"] + max(0, local - target["local_baseline"])
        items.append({**target, "inbound": entered,
                      "remaining": max(0, target["quantity"] - entered)})
    done = bool(items) and all(t["remaining"] == 0 for t in items)
    state = "cancelled" if flag.cancelled_at else (
        "completed" if flag.completed_at or done else "active")
    return {
        "id": flag.id, "order_sn": flag.order_sn, "whole_order": flag.whole_order,
        "items": items, "reason": flag.reason, "status": state,
        "marked_by_name": flag.marked_by_name, "marked_at": flag.marked_at,
        "updated_at": flag.updated_at, "completed_at": flag.completed_at,
        "cancelled_at": flag.cancelled_at, "cancelled_by_name": flag.cancelled_by_name,
    }


def finish_completed(db, order_sns):
    flags = db.query(WarehousePoUrgency).filter(
        WarehousePoUrgency.active_order_sn.in_(set(order_sns))).with_for_update().all()
    totals = inbound_totals(db, [f.order_sn for f in flags])
    for flag in flags:
        if describe(flag, totals)["status"] == "completed":
            flag.completed_at = datetime.now()
            flag.active_order_sn = None
    db.flush()


def reconcile_inbound(db, record):
    """在入库原事务提交前调用；数量来自落库快照，不等待领星网络推送。"""
    sns = {record.order_sn} if record.order_sn else set()
    sns.update(c.get("order_sn") for c in (record.combo_json or {}).get("children", [])
               if c.get("order_sn"))
    if not sns:
        return
    lock_orders(db, sns)
    finish_completed(db, sns)


def mark(db, selections, reason, user):
    sns = [s.order_sn for s in selections]
    if len(set(sns)) != len(sns):
        raise ValueError("同一张采购单只能选择一次")
    rows = source.order_items(sns)
    grouped = group_items(rows)
    source_status = {r["order_sn"]: r.get("status_text") or "" for r in rows}
    lock_orders(db, sns)
    finish_completed(db, sns)
    totals = inbound_totals(db, sns)
    known_totals = known_inbound_totals(db, sns, totals)
    result, created = [], []
    for selection in sorted(selections, key=lambda s: s.order_sn):
        sn = selection.order_sn
        available = grouped.get(sn, {})
        if not available:
            raise ValueError(f"{sn} 没有有效采购明细，请重新搜索")
        if "作废" in source_status[sn] or "取消" in source_status[sn]:
            raise ValueError(f"{sn} 已作废或取消，不可加急")
        skus = sorted(available) if selection.whole_order else selection.skus
        if not skus or not set(skus).issubset(available):
            raise ValueError(f"{sn} 请选择该采购单中的 SKU 或整单")
        flag = db.query(WarehousePoUrgency).filter_by(active_order_sn=sn).first()
        old_targets = {**(flag.baseline_targets or {}),
                       **{t["sku"]: t for t in flag.targets}} if flag else {}
        targets = []
        for sku in skus:
            item = available[sku]
            if not item["quantity_known"]:
                raise ValueError(f"{sn} / {sku} 采购数量缺失，暂不能自动核对完成")
            if item["quantity"] <= 0:
                if selection.whole_order:
                    continue
                raise ValueError(f"{sn} / {sku} 没有待采购数量")
            local = totals.get((sn, sku), 0)
            old = old_targets.get(sku)
            
            targets.append({
                "sku": sku, "product_name": item["product_name"],
                "quantity": item["quantity"],
                "inbound_baseline": old["inbound_baseline"] if old else max(
                    item["erp_inbound"], known_totals.get((sn, sku), local)),
                "local_baseline": old["local_baseline"] if old else local,
            })
        if not targets:
            raise ValueError(f"{sn} 没有可加急的 SKU")
        now = datetime.now()
        if flag is None:
            flag = WarehousePoUrgency(
                order_sn=sn, active_order_sn=sn, marked_by=user.id,
                marked_by_name=user.full_name or user.username, marked_at=now)
            db.add(flag)
            created.append(flag)
        flag.targets = targets
        flag.baseline_targets = {
            sku: {key: target[key] for key in ("sku", "inbound_baseline", "local_baseline")}
            for sku, target in {**old_targets, **{t["sku"]: t for t in targets}}.items()
        }
        flag.whole_order = selection.whole_order
        flag.reason = reason
        flag.updated_at = now
        if describe(flag, totals)["status"] == "completed":
            raise ValueError(f"{sn} 所选范围已全部入库，无需加急")
        db.flush()
        result.append(describe(flag, totals))
    return result, created


def cancel(db, flag_id, user):
    flag = db.get(WarehousePoUrgency, flag_id)
    if flag is None:
        raise ValueError("加急记录不存在")
    lock_orders(db, [flag.order_sn])
    db.refresh(flag)
    if flag.active_order_sn:
        flag.cancelled_at = datetime.now()
        flag.cancelled_by = user.id
        flag.cancelled_by_name = user.full_name or user.username
        flag.active_order_sn = None
        db.flush()
    return describe(flag, inbound_totals(db, [flag.order_sn]))


def list_flags(db, *, active_only=False, order_sns=None, offset=0, limit=50):
    query = db.query(WarehousePoUrgency)
    if active_only:
        query = query.filter(WarehousePoUrgency.active_order_sn.isnot(None))
    if order_sns is not None:
        if not order_sns:
            return []
        query = query.filter(WarehousePoUrgency.order_sn.in_(order_sns))
    flags = query.order_by(WarehousePoUrgency.id.desc()).offset(offset).limit(limit).all()
    totals = inbound_totals(db, [f.order_sn for f in flags])
    return [describe(f, totals) for f in flags]


def search(db, q, offset=0, limit=20):
    orders = source.search_orders(q, offset, limit)
    more = len(orders) > limit
    orders = orders[:limit]
    sns = [o["order_sn"] for o in orders]
    grouped = group_items(source.order_items(sns))
    totals = inbound_totals(db, sns)
    known_totals = known_inbound_totals(db, sns, totals)
    flags = list_flags(db, active_only=True, order_sns=sns, limit=20)
    current = {f["order_sn"]: f for f in flags if f["status"] == "active"}
    for order in orders:
        sn = order["order_sn"]
        order["items"] = list(grouped.get(sn, {}).values())
        for item in order["items"]:
            item["inbound"] = max(item["erp_inbound"], known_totals.get((sn, item["sku"]), 0))
        order["urgency"] = current.get(sn)
    return {"rows": orders, "has_more": more}


def status(db, *, package_ids=(), unit_ids=(), order_sns=()):
    """批量投影；包裹尚未点数时只能说 PO 含加急 SKU，不能断言该 SKU 就在本箱。"""
    from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit
    from purchase_warehouse.receiving.models import WarehousePackage as Package

    pairs_by_unit = defaultdict(set)
    pairs_by_pkg = defaultdict(set)
    orders_by_pkg = defaultdict(set)
    if package_ids or unit_ids:
        for item in db.query(Item).filter(or_(
                Item.package_id.in_(package_ids), Item.unit_id.in_(unit_ids))).all():
            if item.order_sn and item.sku:
                pairs_by_unit[item.unit_id].add((item.order_sn, item.sku))
                pairs_by_pkg[item.package_id].add((item.order_sn, item.sku))
    
    if unit_ids:
        for unit in db.query(Unit).filter(Unit.id.in_(unit_ids)).all():
            for child in unit.combo_children_json or []:
                for sn in child.get("order_sns") or []:
                    if child.get("sku"):
                        pairs_by_unit[unit.id].add((sn, child["sku"]))
    packages = db.query(Package).filter(Package.id.in_(package_ids)).all() if package_ids else []
    for p in packages:
        for value in p.matched_orders_json or []:
            sn = value.get("order_sn") if isinstance(value, dict) else value
            if sn:
                orders_by_pkg[p.id].add(sn)
    sns = set(order_sns)
    for pairs in [*pairs_by_unit.values(), *pairs_by_pkg.values()]:
        sns.update(sn for sn, _ in pairs)
    for values in orders_by_pkg.values():
        sns.update(values)
    flags = list_flags(db, active_only=True, order_sns=sns, limit=1000)
    flags = [f for f in flags if f["status"] == "active"]

    def match(pairs, orders=()):
        found = []
        for flag in flags:
            skus = {t["sku"] for t in flag["items"]}
            if flag["order_sn"] in orders or any(
                    sn == flag["order_sn"] and sku in skus for sn, sku in pairs):
                found.append({
                    "id": flag["id"], "order_sn": flag["order_sn"],
                    "whole_order": flag["whole_order"], "skus": sorted(skus),
                    "reason": flag["reason"], "marked_by_name": flag["marked_by_name"],
                })
        return found

    return {
        "packages": {pid: match(pairs_by_pkg[pid], orders_by_pkg[pid]) for pid in package_ids},
        "units": {uid: match(pairs_by_unit[uid]) for uid in unit_ids},
        "orders": {sn: match((), [sn]) for sn in order_sns},
    }
