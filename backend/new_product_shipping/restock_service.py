"""Read current restock dispatch advice and allocate read-only shipment drafts."""
from collections import defaultdict
from datetime import datetime
import json
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from product_lifecycle.services.logistics_modes import normalize as normalize_transport
from restock_board.execution_advice import TABLES, execution_fields, jingpu_execution_fields, validated_dispatch_allocation
from .service import load_manual_candidates, quantity, recent_plan


def normalized(value):
    return str(value or "").strip().casefold()


def validate_targets(destinations, targets):
    seen, sku_stores, operators = set(), {}, set()
    for target in targets:
        sid, sku = target["sid"], normalized(target["local_sku"])
        destination = destinations.get(sid)
        if destination is None:
            raise HTTPException(403, "目标店铺不在当前权限范围内")
        operators.add(destination["operator"].strip())
        key = (sid, sku)
        if key in seen:
            raise HTTPException(422, "同店铺同SKU仅保留一个商品，避免重复分配")
        if sku in sku_stores and sku_stores[sku] != sid:
            raise HTTPException(422, "同SKU跨店共享库存，请分开核实后办理")
        seen.add(key)
        sku_stores[sku] = sid
    if len(operators) != 1 or not next(iter(operators), ""):
        raise HTTPException(422, "一次只能处理同一位已明确归属运营的商品")


def load_advice(conn, destinations, targets, today, *, allow_missing_source=False):
    result = {}
    grouped = defaultdict(set)
    selected_skus = defaultdict(set)
    for target in targets:
        destination = destinations[target["sid"]]
        scope = destination.get("scope", "puhuo")
        grouped[scope].add(destination["name"])
        selected_skus[scope].add(target["local_sku"])
    for scope, shops in grouped.items():
        query = text(f"SELECT * FROM {TABLES[scope]} WHERE snapshot_date=:day AND shop IN :shops AND local_sku IN :skus").bindparams(
            bindparam("shops", expanding=True), bindparam("skus", expanding=True))
        records = defaultdict(list)
        try:
            source_rows = list(conn.execute(query, {"day": today, "shops": sorted(shops), "skus": sorted(selected_skus[scope])}).mappings())
        except SQLAlchemyError as exc:
            original = getattr(exc, "orig", exc)
            args = getattr(original, "args", ())
            missing_table = (args and args[0] == 1146) or str(original) == f"no such table: {TABLES[scope]}"
            if allow_missing_source and missing_table and TABLES[scope] in str(original):
                continue
            raise
        for row in source_rows:
            key = tuple(normalized(row.get(field)) for field in
                        ("shop", "operator_name", "asin", "seller_sku", "local_sku"))
            records[key].append(dict(row))
        for target in targets:
            destination = destinations[target["sid"]]
            if destination.get("scope", "puhuo") != scope:
                continue
            key = tuple(normalized(value) for value in (destination["name"], destination["operator"],
                        target["asin"], target["seller_sku"], target["local_sku"]))
            matches = records.get(key, [])
            if len(matches) != 1:
                continue
            record = matches[0]
            fields = jingpu_execution_fields(record) if scope == "jingpu" else execution_fields(record)
            advice = fields.get("executionAdvice")
            if (not advice
                    or normalized(advice["identity"].get("localSku")) != normalized(target["local_sku"])):
                continue
            payload = record.get("payload_json") or {}
            try:
                payload = json.loads(payload) if isinstance(payload, str) else payload
            except (ValueError, TypeError):
                continue
            if not isinstance(payload, dict):
                continue
            allocation = validated_dispatch_allocation(advice)
            if allocation is None:
                continue
            channels = allocation["channels"]
            counts = [quantity(channels.get(channel)) for channel in ("air", "kahang", "sea", "total")]
            if any(value is None for value in counts) or sum(counts[:3]) != counts[3]:
                continue
            generated = advice["source"].get("generatedAt")
            try:
                stamp = datetime.fromisoformat(str(generated))
                current = datetime.now(ZoneInfo("Asia/Shanghai"))
                stamp = stamp.replace(tzinfo=ZoneInfo("Asia/Shanghai")) if stamp.tzinfo is None else stamp
                if stamp > current or stamp.date() != today:
                    continue
            except (ValueError, TypeError):
                continue
            
            
            
            signed = quantity(payload.get("signedNotStocked"))
            signed_blocked = quantity(payload.get("signedBlockedQty")) or 0
            signed = max(allocation["availableSigned"], (signed or 0) - signed_blocked)
            result[(target["sid"], normalized(target["local_sku"]))] = dict(
                suggested_quantity=counts[3], suggested_channels=dict(zip(("air", "kahang", "sea", "total"), counts)),
                executable_channels=dict(zip(("air", "kahang", "sea", "total"), counts)),
                snapshot_date=today.isoformat(), snapshot_source=TABLES[scope],
                snapshot_signed_quantity=signed, dispatch_basis=allocation["input"]["mode"],
                snapshot_id=advice["identity"]["snapshotId"], allocation_version=allocation["version"],
                dispatch_allocation=allocation, snapshot_ready_quantity=allocation["readyQty"],
                snapshot_generated_at=str(generated))
    return result


def load_plan_balances(conn, skus, today, *, routing_reservations=None, cutoffs=None, current_reservations=None):
    """Existing forms have no warehouse identity; reserve each SKU conservatively."""
    query = text("""SELECT sd.sku_code, sd.delivery_store, sd.plan_quantity, sd.actual_quantity, sd.delivery_date,
                           sd.transport_channel, sp.start_time, sp.end_time, sp.status
                    FROM sku_details sd LEFT JOIN shipping_process sp ON sp.serial_number=sd.serial_number
                    WHERE sd.sku_code IN :skus LIMIT 10001""").bindparams(bindparam("skus", expanding=True))
    records = conn.execute(query, {"skus": skus}).mappings().all()
    if len(records) > 10000:
        raise HTTPException(422, "历史计划过多，请缩小商品范围")
    reserved, blocked, history = defaultdict(int), set(), defaultdict(list)
    for raw in records:
        row, sku = dict(raw), normalized(raw["sku_code"])
        status = str(row["status"] or "").upper()
        if status in {"CANCELED", "REJECTED"}:
            continue
        submitted = row.get("start_time") or row.get("delivery_date")
        try:
            stamp = datetime.fromisoformat(str(submitted)) if not isinstance(submitted, datetime) else submitted
            submitted_day = stamp.date()
        except (ValueError, TypeError):
            blocked.add(sku)
            continue
        if submitted_day > today:
            blocked.add(sku)
            continue
        if status in {"PENDING", "APPROVED"}:
            planned, staged = quantity(row["plan_quantity"]), quantity(row["actual_quantity"])
            completed = False
            if status == "APPROVED":
                try:
                    datetime.fromisoformat(str(row.get("end_time") or "").strip())
                    completed = True
                except (ValueError, TypeError):
                    pass
            local_hold = 0 if completed else max(0, (planned or 0) - (staged or 0))
            if planned is None or staged is None or (local_hold and not recent_plan(row, today)):
                blocked.add(sku)
            else:
                
                
                
                reserved[sku] += local_hold
                key = (normalized(row["delivery_store"]), sku)
                mode = normalize_transport(row["transport_channel"])["transport"]
                route = {"air": "air", "land": "kahang", "sea": "sea"}.get(mode, "unknown")
                if current_reservations is not None:
                    current_reservations[key][route] += local_hold
                cutoff = (cutoffs or {}).get(key)
                if routing_reservations is not None and cutoff and stamp.replace(tzinfo=None) >= cutoff:
                    
                    
                    
                    
                    demand = max(planned, staged)
                    routing_reservations[key][route] += demand
        else:
            blocked.add(sku)
        channel = str(row["transport_channel"] or "").strip()
        if status in {"PENDING", "APPROVED"} and channel and (quantity(row["plan_quantity"]) or 0) > 0:
            mode = normalize_transport(channel)
            if mode["transport"] in {"air", "land", "sea"} and not mode["ambiguous"] and not mode["suspended"]:
                
                history[(normalized(row["delivery_store"]), sku, mode["transport"])].append(
                    (stamp.replace(tzinfo=None), channel))
    defaults = {}
    for key, values in history.items():
        latest = max(stamp for stamp, _ in values)
        channels = {channel for stamp, channel in values if stamp == latest}
        if len(channels) == 1:
            defaults[key] = next(iter(channels))
    return reserved, blocked, defaults


def reconcile_signed_supply(rows, suggestion):
    """Reuse source receipts only within the current authorized PO balance."""
    signed_left = max(0, (suggestion or {}).get("snapshot_signed_quantity", 0)
                      - sum(row["signed_available"] for row in rows))
    for row in rows:
        pending = quantity(row.get("purchase_unentered_quantity"))
        if pending is not None:
            added = min(signed_left, max(0, pending - row["signed_available"]))
            row["signed_available"] += added
            signed_left -= added
        if row["status"] in {"无仓库可用库存", "待处理计划已占用可发量"} and row["signed_available"] > 0:
            row["status"] = "可发货"


def warehouse_quantity(rows, target):
    """Only current finished inventory for the re-resolved Offer; no receipts or holds."""
    if not rows:
        return None, "本次仓库查询未返回完整商品结果，请重试"
    if any(str(item.get("sid") or "") != str(target["sid"])
           or normalized(item.get("sku")) != normalized(target["local_sku"])
           or normalized(item.get("asin")) != normalized(target["asin"])
           or normalized(item.get("msku")) != normalized(target["seller_sku"])
           or not str(item.get("fnsku") or "").strip() for item in rows):
        return None, "当前链接身份或FNSKU不完整，请刷新商品后核对库存"
    invalid = {"SKU未登记", "产品登记冲突", "仓库库存待核对", "目标店铺链接匹配冲突", "目标店铺待补链接"}
    issue = next((item for item in rows if item.get("status") in invalid), None)
    if issue is not None:
        return None, issue.get("issue_detail") or issue["status"]
    values = [quantity(item.get("available")) for item in rows]
    if None in values:
        return None, "仓库可用数量缺失或格式异常，请核对同步库存"
    return sum(values), ""


def load_queue_stock_balances(conn, destinations, candidates, signed_loader, today=None, *, current_only=False):
    """Check authorized queue offers against current stock, without creating drafts."""
    from mwkj2_api.ops_terminal_queue import shipping_stock_key

    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    unknown = dict(currentShippingStockQuantity=None, currentShippingStockStatus="unknown")
    if current_only:
        unknown.update(currentShippingSignedQuantity=None, currentShippingPendingQuantity=None,
                       currentShippingReservedQuantity=None, currentShippingWarehouseQuantity=None,
                       currentShippingWarehouseStatus="unknown", currentShippingStockReason="当前库存尚未核实",
                       currentShippingStockCheckedAt=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"))
    result = {shipping_stock_key(row): dict(unknown) for row in candidates}
    grouped = defaultdict(dict)
    for row in candidates:
        key = shipping_stock_key(row)
        destination = destinations.get(str(row.get("sid") or ""))
        if (not all(key) or destination is None
                or normalized(row.get("shop")) != normalized(destination["name"])
                or normalized(row.get("operator")) != normalized(destination["operator"])):
            if current_only:
                result[key]["currentShippingStockReason"] = "当前店铺或运营归属不一致，请刷新商品后读取库存"
            continue
        grouped[(destination["sid"], normalized(row["localSku"]))][key] = row

    by_sid = defaultdict(list)
    for (sid, _), offers in grouped.items():
        
        if len(offers) == 1:
            by_sid[sid].append(next(iter(offers.values())))
        elif current_only:
            for key in offers:
                result[key]["currentShippingStockReason"] = "同店SKU对应多个链接，库存归属需逐链接核对"
    skus = sorted({row["localSku"] for rows in by_sid.values() for row in rows})
    if not skus:
        return result
    balances, blocked = {}, set()
    for start in range(0, len(skus), 200):
        reserved, uncertain, _ = load_plan_balances(conn, skus[start:start + 200], today)
        balances.update(reserved)
        blocked.update(uncertain)

    checked_orders, signed_orders = set(), {}
    def cached_signed_loader(orders):
        missing = sorted(set(orders) - checked_orders)
        if missing:
            signed_orders.update(signed_loader(missing))
            checked_orders.update(missing)
        return {order: signed_orders[order] for order in orders if order in signed_orders}

    for sid, rows in by_sid.items():
        rows.sort(key=lambda row: row["localSku"])
        for start in range(0, len(rows), 200):
            targets = rows[start:start + 200]
            offers = {row["localSku"]: dict(sid=sid, asin=row["asin"],
                      seller_sku=row["sellerSku"], local_sku=row["localSku"]) for row in targets}
            inventory = load_manual_candidates(conn, destinations[sid], list(offers),
                signed_loader=cached_signed_loader, offers=offers, apply_shared_reservations=False)
            source_targets, scopes = [], set()
            if not current_only:
                for row in targets:
                    compact = row.get("_executionQueue")
                    if isinstance(compact, dict):
                        if compact.get("hasAllocation") is not True:
                            continue
                        scope = compact.get("scope", "puhuo")
                    else:
                        advice = row.get("executionAdvice") or {}
                        if validated_dispatch_allocation(advice) is None:
                            continue
                        scope = advice.get("source", {}).get("scope", "puhuo")
                    source_targets.append(offers[row["localSku"]])
                    scopes.add(scope)
            snapshot_advice = {}
            if source_targets:
                scoped_destination = dict(destinations[sid])
                if len(scopes) == 1:
                    scoped_destination["scope"] = next(iter(scopes))
                    snapshot_advice = load_advice(conn, {sid: scoped_destination}, source_targets, today)
            stock_by_sku = defaultdict(list)
            for item in inventory:
                stock_by_sku[normalized(item["sku"])].append(item)
            for row in targets:
                sku = normalized(row["localSku"])
                warehouses = stock_by_sku.get(sku, [])
                if current_only:
                    facts = result[shipping_stock_key(row)]
                    stock, reason = warehouse_quantity(warehouses, offers[row["localSku"]])
                    facts.update(currentShippingWarehouseQuantity=stock,
                                 currentShippingWarehouseStatus="unknown" if stock is None else "available" if stock > 0 else "unavailable")
                    if stock is None:
                        facts["currentShippingStockReason"] = reason
                        continue
                if not current_only:
                    reconcile_signed_supply(warehouses, snapshot_advice.get((sid, sku)))
                elif warehouses and not any(item.get("is_combo") for item in warehouses):
                    
                    
                    for field, source in (("currentShippingSignedQuantity", "signed_available"),
                                          ("currentShippingPendingQuantity", "signed_pending_verification_quantity")):
                        counts = [quantity(item.get(source)) for item in warehouses]
                        result[shipping_stock_key(row)][field] = sum(counts) if None not in counts else None
                if (not warehouses or sku in blocked
                        or any(item["available"] is None for item in warehouses)
                        or any(item["status"] not in {"可发货", "无仓库可用库存", "待处理计划已占用可发量"}
                               for item in warehouses)):
                    if current_only:
                        facts["currentShippingStockReason"] = ("已有发货计划数量、实际出库量或完成状态待核；库存已取得，新增可发量待核"
                            if sku in blocked else next((item.get("issue_detail") or item["status"] for item in warehouses
                                if item["status"] not in {"可发货", "无仓库可用库存", "待处理计划已占用可发量"}), "仓库库存未完整核实"))
                    continue
                reserved = balances.get(sku, 0)
                total = sum(item["available"] + item["signed_available"] for item in warehouses)
                
                
                capacity = sum(max(0, item["available"] + item["signed_available"] - reserved)
                               for item in warehouses)
                remaining = min(max(0, total - reserved), capacity)
                if not current_only and (sid, sku) in snapshot_advice:
                    remaining = min(remaining, snapshot_advice[(sid, sku)]["snapshot_ready_quantity"])
                result[shipping_stock_key(row)].update(currentShippingStockQuantity=remaining,
                    currentShippingStockStatus="available" if remaining > 0 else "unavailable")
                if current_only:
                    result[shipping_stock_key(row)]["currentShippingReservedQuantity"] = reserved
                    result[shipping_stock_key(row)]["currentShippingStockReason"] = ""
    return result


def load_restock_candidates(conn, destinations, targets, signed_loader, today=None, *, planning_mode="suggestion",
                            prefill_suggestions=False, live_listings=None):
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    validate_targets(destinations, targets)
    manual = planning_mode == "manual"
    if manual:
        advice = load_advice(conn, destinations, targets, today, allow_missing_source=True) if prefill_suggestions else {}
    else:
        advice = load_advice(conn, destinations, targets, today)
    cutoffs = {}
    for (sid, sku), suggestion in advice.items():
        try:
            cutoffs[(normalized(destinations[sid]["name"]), sku)] = datetime.fromisoformat(
                suggestion["snapshot_generated_at"]).replace(tzinfo=None)
        except (ValueError, TypeError):
            pass
    new_reserved = defaultdict(lambda: defaultdict(int))
    current_reserved = defaultdict(lambda: defaultdict(int))
    balances, blocked, channels = load_plan_balances(conn, sorted({target["local_sku"] for target in targets}), today,
        routing_reservations=new_reserved, cutoffs=cutoffs, current_reservations=current_reserved)
    for (sid, sku), suggestion in advice.items():
        counts = suggestion["executable_channels"]
        plan_key = (normalized(destinations[sid]["name"]), sku)
        occupancy = new_reserved[plan_key]
        
        
        net_increase = max(0, sum(current_reserved[plan_key].values())
                           - suggestion["dispatch_allocation"]["heldQty"])
        unknown = occupancy["unknown"] + max(0, net_increase - sum(occupancy.values()))
        for mode in ("air", "kahang", "sea"):
            covered = min(counts[mode], occupancy[mode])
            counts[mode] -= covered
            unknown += occupancy[mode] - covered
        
        
        for mode in ("air", "kahang", "sea"):
            used = min(unknown, counts[mode])
            counts[mode] -= used
            unknown -= used
        counts["total"] = sum(counts[mode] for mode in ("air", "kahang", "sea"))
    grouped = defaultdict(list)
    for target in targets:
        grouped[target["sid"]].append(target)
    rows = []
    for sid, store_targets in grouped.items():
        offers = {target["local_sku"]: target for target in store_targets}
        live = {"live_listings": live_listings[sid]} if live_listings and sid in live_listings else {}
        rows.extend(load_manual_candidates(conn, destinations[sid], list(offers), signed_loader=signed_loader,
                                          offers=offers, apply_shared_reservations=False, **live))
    by_sku = defaultdict(list)
    for row in rows:
        by_sku[(row["sid"], normalized(row["sku"]))].append(row)
    for key, group in by_sku.items():
        sid, sku = key
        suggestion = advice.get(key)
        reserved = balances[sku]
        if not manual:
            reconcile_signed_supply(group, suggestion)
        invalid_stock = any(row["available"] is None for row in group)
        total = sum(row["available"] + row["signed_available"] for row in group) if not invalid_stock else None
        inventory_known = ((manual or suggestion is not None) and total is not None and sku not in blocked
            and all(row["status"] in {"可发货", "无仓库可用库存", "待处理计划已占用可发量"} for row in group))
        
        
        current_ready = min(max(0, total - reserved),
            sum(max(0, row["available"] + row["signed_available"] - reserved) for row in group)) if inventory_known else None
        remaining = current_ready
        if current_ready is not None and not manual:
            current_ready = min(suggestion["snapshot_ready_quantity"], current_ready)
            remaining = min(suggestion["executable_channels"]["total"], current_ready)
        suggested_modes = [mode for mode in ("air", "kahang", "sea")
                           if suggestion and suggestion["suggested_channels"][mode] > 0]
        channel, channel_source = "", ""
        if len(suggested_modes) == 1:
            mode, label = {"air": ("air", "空派"), "kahang": ("land", "卡航"),
                           "sea": ("sea", "海派")}[suggested_modes[0]]
            channel = channels.get((normalized(destinations[sid]["name"]), sku, mode), "")
            channel_source = f"本次{label}建议 · " + ("同类历史渠道" if channel else "请选渠道")
        elif len(suggested_modes) > 1:
            channel_source = "多种发货方式 · 请按建议选择"
        unassigned = (min(suggestion["executable_channels"]["total"], current_ready or 0)
                      if suggestion else 0) if manual else remaining or 0
        modes_left = dict(suggestion["executable_channels"]) if suggestion else {}
        for row in group:
            row.update(suggestion or dict(suggested_quantity=None, suggested_channels=None, snapshot_date="", snapshot_source="",
                snapshot_id=None, snapshot_generated_at="", allocation_version="", dispatch_allocation=None))
            row["executable_channels"] = dict(air=0, kahang=0, sea=0, total=0)
            
            
            row["purchase_orders"] = sorted(set(row.get("signed_orders", []) + row.get("entered_orders", [])))
            row["purchase_plans"] = []
            row["source"] = "restock"
            row["planning_mode"] = planning_mode
            row.update(global_pending_reserved=None if sku in blocked else reserved, current_ready_quantity=current_ready,
                       current_stock_reason=("已有发货计划数量、实际出库量或完成状态待核" if sku in blocked else
                           "仓库库存未完整核实" if invalid_stock else row.get("issue_detail") or row["status"] if current_ready is None else ""),
                       remaining=remaining, quantity=0, max_quantity=None if remaining is None else 0,
                       channel=channel, channel_source=channel_source,
                       allocation_note="待处理计划按SKU保守占用各仓" if reserved else "")
            if (row["status"] == "待处理计划已占用可发量" and remaining is not None and remaining > 0
                    and row["available"] + row["signed_available"] > reserved):
                row["status"] = "可发货"
            if row["status"] != "可发货":
                continue
            if sku in blocked:
                row["status"] = "已有待处理计划待核对"
            elif invalid_stock:
                row["status"] = "仓库库存待核对"
            elif suggestion is None and not manual:
                row["status"] = "当日发货建议待核对"
            elif row["available"] + row["signed_available"] == 0:
                row["status"] = "无仓库可用库存"
            elif not manual and suggestion["suggested_quantity"] == 0:
                row["status"] = "待处理计划已占用可发量" if reserved >= total else "发货建议待核对"
            else:
                row["allocation_available"] = max(0, row["available"] - reserved)
                row["allocation_signed_available"] = max(0, row["signed_available"] - max(0, reserved - row["available"]))
                row["max_quantity"] = min(remaining, row["allocation_available"] + row["allocation_signed_available"])
                row["quantity"] = min(unassigned, row["max_quantity"])
                unassigned -= row["quantity"]
                mode_capacity = row["quantity"]
                for mode in ("air", "kahang", "sea"):
                    count = min(mode_capacity, modes_left.get(mode, 0))
                    row["executable_channels"][mode] = count
                    if mode in modes_left:
                        modes_left[mode] -= count
                    mode_capacity -= count
                row["executable_channels"]["total"] = row["quantity"]
                if row["max_quantity"] == 0:
                    row["status"] = "待处理计划已占用可发量" if reserved else "无仓库可用库存"
    return rows
