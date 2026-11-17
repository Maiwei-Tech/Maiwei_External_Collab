"""Reconstruct fees for current remaining good stock, not historical daily balances."""
import copy
import logging
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from procurement_clearance import execution, live_inventory, records, service

log = logging.getLogger(__name__)
PATH = "/erp/sc/routing/data/local_inventory/getBatchDetailList"


def fetch(sku, wids):
    output, offset, expected = [], 0, None
    while True:
        result = execution.api_read(PATH, {"offset": offset, "length": 400, "show_zero_stock": 0,
            "wids": ",".join(sorted(wids)), "search_field": "sku", "search_value": sku})
        data, total = result.get("data"), result.get("total")
        if not isinstance(data, list) or isinstance(total, bool) or not str(total).isdigit():
            raise service.ConversionError("批次分页不完整")
        total = int(total)
        if total > 50000 or (expected is not None and expected != total):
            raise service.ConversionError("批次数量在读取期间变化或超过上限")
        if len(data) != min(400, max(0, total-offset)):
            raise service.ConversionError("批次分页缺失")
        output.extend(r for r in data if str(r.get("sku") or "").casefold() == sku.casefold() and str(r.get("wid")) in wids)
        offset += len(data); expected = total
        if offset >= total: break
    seen = set()
    for row in output:
        identity = (str(row.get("wid")), str(row.get("batch_no") or ""))
        if not identity[1] or identity in seen:
            raise service.ConversionError("批次号缺失或分页重复")
        seen.add(identity)
    return output


def calculate(inventory, batches, as_of):
    from procurement_clearance.retention import forecast
    allowed = {(str(r.get("sellerId") or "0"), str(r.get("fnsku") or "")) for r in inventory.get("ownership", [])}
    result, notes, total_good, eligible, unknown, exact = [], [], 0, 0, 0, Decimal(0)
    for raw in batches:
        if (str(raw.get("store_id") or "0"), str(raw.get("fnsku") or "")) not in allowed:
            continue
        good = live_inventory.quantity(raw.get("good_num"), "批次良品数量")
        
        
        total_good += good
        if not good: continue
        stamp = str(raw.get("purchase_in_time") or "").strip()
        entry = {"batchNo": str(raw["batch_no"]), "inboundAt": stamp, "quantity": good,
                 "sellerId": str(raw.get("store_id") or "0"), "fnsku": str(raw.get("fnsku") or ""),
                 "sourceAge": raw.get("inventory_age")}
        try:
            arrival = datetime.fromisoformat(stamp).date()
            if arrival > as_of: raise ValueError("future receipt")
        except ValueError:
            unknown += good
            result.append({**entry, "status": "missing_date", "amount": None})
            continue
        age = (as_of-arrival).days
        source_age = str(raw.get("inventory_age") or "").strip()
        if source_age.isdigit() and int(source_age) != age:
            notes.append("批次库龄与入库日期计算天数不一致")
        start = arrival + timedelta(days=121)
        days = max(0, age-120)
        fee = forecast(good, inventory["isChild"], {"deadline": as_of.isoformat()}, start) if days else None
        if days:
            eligible += good
            exact += Decimal(good)*Decimal(fee["rate"])*sum((Decimal(s["days"])/Decimal(s["daysInMonth"]) for s in fee["segments"]), Decimal(0))
        result.append({**entry, "status": "calculated", "ageDays": age, "chargeStart": start.isoformat(),
                       "chargeDays": days, "amount": fee["amount"] if fee else "0.00", "segments": fee["segments"] if fee else []})
    if total_good != inventory["stock"]: notes.append("批次剩余良品数量与库存快照在仓数量不一致")
    if unknown: notes.append("部分剩余库存缺少有效入库时间")
    if eligible != inventory["aged120"]: notes.append("按入库日期计算的超120天数量与库龄区间数量不一致")
    amount = str(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return {"status": "needs_review" if notes else "calculated", "asOf": as_of.isoformat(),
            "queriedAt": records.now().isoformat(), "amount": None if notes else amount, "knownSubtotal": amount,
            "stockQuantity": total_good, "eligibleQuantity": eligible, "missingDateQuantity": unknown,
            "monthlyRate": "0.10" if inventory["isChild"] else "0.30", "batches": result, "notes": list(dict.fromkeys(notes)),
            "rule": "remaining_batch_over120_calendar_prorated_v1",
            "basis": "按当前剩余良品从库龄第121天回算；含截止日；按各自然月实际天数折算；不是每日历史库存账单"}


def enrich(inventories, as_of):
    """Bounded SKU reads; per-item errors never become zero fees."""
    wids = live_inventory.warehouse_ids()
    wanted = sorted({row["sku"] for row in inventories.values()})
    raw = {}
    for i, sku in enumerate(wanted, 1):
        try:
            raw[sku.casefold()] = fetch(sku, set(wids.values()))
        except Exception:
            raw[sku.casefold()] = None
            log.warning("event=clearance.batch_costs.sku_read_failed")
        if i % 20 == 0 or i == len(wanted):
            log.info("event=clearance.batch_costs.progress completed=%s total=%s", i, len(wanted))
    output = {}
    for identity, inventory in inventories.items():
        values = raw[inventory["sku"].casefold()]
        try:
            if values is None: raise service.ConversionError("批次接口读取失败")
            output[identity] = calculate(inventory, [r for r in values if str(r.get("wid")) == wids[inventory["warehouse"]]], as_of)
        except Exception:
            output[identity] = {"status": "error", "amount": None, "asOf": as_of.isoformat(),
                                "queriedAt": records.now().isoformat(), "batches": [], "notes": ["批次数据读取或校验失败，请刷新重试"]}
    return output


def refresh_current(token):
    from procurement_clearance import retention as r
    with records.SessionLocal() as db:
        rows = db.query(r.Item).filter_by(active=1).all()
        copies = {row.id: copy.deepcopy(row.inventory) for row in rows if row.inventory.get("aged120", 0) > 0}
    try:
        calculated = enrich(copies, r.today())
        with records.SessionLocal() as db:
            state = db.execute(select(r.Sync).where(r.Sync.id == 1).with_for_update()).scalar_one()
            if state.payload.get("token") != token: return
            for identity, costs in calculated.items():
                item = db.execute(select(r.Item).where(r.Item.id == identity).with_for_update()).scalar_one_or_none()
                if not item or not item.active or item.inventory != copies[identity]: continue
                item.inventory = {**item.inventory, "batchCosts": costs}
            state.payload = {**state.payload, "status": "succeeded", "batchQueriedAt": records.now().isoformat(), "error": ""}
            db.commit()
    except Exception:
        log.exception("Batch costs refresh failed")
        with records.SessionLocal() as db:
            state = db.get(r.Sync, 1)
            if state.payload.get("token") == token:
                state.payload = {**state.payload, "status": "failed", "error": "批次费用刷新失败，保留旧结果"}
                db.commit()
