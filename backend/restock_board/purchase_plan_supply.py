"""Unfinished procurement evidence, separate from changes after the advice snapshot."""
import json
from collections import defaultdict
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from . import purchase_action_source

ACTIVE_ORDERS = {1, 2, 3, 121}


def freshness(conn, at, api):
    times, sources, errors = [], [], []
    for table, key, label in (("erp_purchase_plan_sync_state", "purchase_plans_incremental", "采购计划"),
                       ("erp_purchase_order_sync_state", "purchase_orders_incremental", "采购单")):
        records = conn.execute(text(f"SELECT last_success_end_time FROM {table} WHERE sync_key=:key LIMIT 2"), {"key": key}).all()
        value = api.stamp(records[0][0]) if len(records) == 1 else None
        if value is None:
            errors.append(f"{label}同步截至时间未取得或记录异常")
            continue
        if value > at + timedelta(minutes=1):
            errors.append(f"{label}同步截至 {value:%Y-%m-%d %H:%M:%S}，晚于当前核对时间")
            continue
        times.append(value)
        sources.append(f"{label}同步截至 {value:%Y-%m-%d %H:%M:%S}")
    if errors:
        return None, None, "；".join(errors) + "。请刷新重试；若仍提示，请联系管理员恢复采购同步。"
    watermark = min(times)
    warning = ("；".join(sources) + "。本次已完整补查同步截至时间之后的领星变更。"
               if at - watermark > timedelta(minutes=90) else None)
    
    
    return watermark, warning, None


def candidates(conn, db, user, offer, sid):
    sku = offer["local_sku"]
    public = purchase_action_source.public_purchase_allowed(conn, db, user, sku)
    params = {"sku": sku, "sid": sid, "public": int(public)}
    plans = [dict(row) for row in conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(8000) */
        p.plan_sn,p.sku,p.sid,p.quantity_plan,p.status,p.create_time,p.is_combo
        FROM erp_purchase_plans p WHERE p.sku=:sku
          AND (p.sid=:sid OR (:public=1 AND COALESCE(p.sid,0)=0))
          AND (p.status IN (2,121) OR (p.status=-2 AND p.is_combo=1 AND (
            EXISTS (SELECT 1 FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
                WHERE i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
                  AND o.status IN (1,2,3,121) AND COALESCE(o.sub_status,0)<>7
                  AND (i.sid=:sid OR (:public=1 AND COALESCE(i.sid,'0') IN ('','0')))
                  AND (i.plan_sn=p.plan_sn OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_QUOTE(p.plan_sn))
                      OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_OBJECT('plan_sn',p.plan_sn))))
            OR EXISTS (SELECT 1 FROM process_plan pt JOIN process_plan_item ci ON ci.ptp_id=pt.ptp_id
                JOIN erp_purchase_order_items i ON i.sku=ci.sku JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
                WHERE pt.purchase_plan_sn=p.plan_sn AND pt.sku=p.sku
                  AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
                  AND o.status IN (1,2,3,121) AND COALESCE(o.sub_status,0)<>7
                  AND (i.sid=:sid OR (:public=1 AND COALESCE(i.sid,'0') IN ('','0')))
                  AND (JSON_CONTAINS(ci.purchase_order_sn,JSON_QUOTE(i.order_sn))
                      OR JSON_CONTAINS(ci.purchase_order_sn,JSON_OBJECT('order_sn',i.order_sn))))
          ))) LIMIT 501"""), params).mappings()]
    if len(plans) > 500:
        raise HTTPException(503, "当前采购来源超出核对上限，请缩小范围")
    names = [plan["plan_sn"] for plan in plans]
    combos = [plan["plan_sn"] for plan in plans if plan["is_combo"] == 1]
    processes, children = [], []
    if combos:
        stmt = text("""SELECT /*+ MAX_EXECUTION_TIME(8000) */ ptp_id,ptp_sn,purchase_plan_sn,sku,sync_time
            FROM process_plan WHERE purchase_plan_sn IN :names AND sku=:sku LIMIT 501""").bindparams(bindparam("names", expanding=True))
        processes = [dict(row) for row in conn.execute(stmt, {"names": combos, "sku": sku}).mappings()]
        if len(processes) > 500:
            raise HTTPException(503, "组合采购来源超出核对上限")
        if processes:
            stmt = text("""SELECT ptp_id,sku,group_rate_count,quantity_purchase_real,purchase_order_sn
                FROM process_plan_item WHERE ptp_id IN :ids LIMIT 2001""").bindparams(bindparam("ids", expanding=True))
            children = [dict(row) for row in conn.execute(stmt, {"ids": [p["ptp_id"] for p in processes]}).mappings()]
            if len(children) > 2000:
                raise HTTPException(503, "组合采购子件超出核对上限")
    process_orders = set()
    for child in children:
        process_orders.update(order_refs(child["purchase_order_sn"]))
    linked = []
    for index, name in enumerate(names):
        params[f"p{index}"] = name
        linked.append(f"i.plan_sn=:p{index} OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_QUOTE(:p{index})) OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_OBJECT('plan_sn',:p{index}))")
    for index, name in enumerate(sorted(process_orders)):
        params[f"o{index}"] = name
        linked.append(f"i.order_sn=:o{index}")
    completed_combo = " OR (o.status=9 AND (" + " OR ".join(f"i.order_sn=:o{index}" for index in range(len(process_orders))) + "))" if process_orders else ""
    rows = [dict(row) for row in conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(8000) */
        i.order_sn,o.create_time FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          AND (o.status IN (1,2,3,121)""" + completed_combo + """) AND COALESCE(o.sub_status,0)<>7
          AND (i.sid=:sid OR (:public=1 AND COALESCE(i.sid,'0') IN ('','0')))
          AND (i.sku=:sku""" + (" OR " + " OR ".join(linked) if linked else "") + ") LIMIT 1001"), params).mappings()]
    if len(rows) > 1000:
        raise HTTPException(503, "未完成采购明细超出核对上限")
    return {"public": public, "plans": plans, "orders": rows, "processes": processes, "children": children}


def order_refs(raw):
    if not raw:
        return set()
    try:
        values = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        raise HTTPException(503, "组合采购单关联异常，请核对原单")
    if not isinstance(values, list):
        raise HTTPException(503, "组合采购单关联异常，请核对原单")
    result = set()
    for value in values:
        name = value.get("order_sn") if isinstance(value, dict) else value
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(503, "组合采购单关联异常，请核对原单")
        result.add(name.strip())
    return result


def refresh(contexts, post, at, deadline, api):
    plans = {plan["plan_sn"]: plan for context in contexts for plan in context["plans"]}
    orders = {order["order_sn"]: order for context in contexts for order in context["orders"]}
    if len(plans) > 500 or len(orders) > 500:
        raise HTTPException(503, "未完成采购单据超出即时核对上限，请缩小范围")
    refreshed_plans, refreshed_orders = [], []
    for records, path, field, output, name_field in (
            (plans, api.PLAN_PATH, "creator_time", refreshed_plans, "plan_sns"),
            (orders, api.ORDER_PATH, "create_time", refreshed_orders, "order_sn")):
        if not records:
            continue
        times = [api.required_time(record["create_time"], "已有采购创建", at) for record in records.values()]
        output.extend(api.live_pages(post, path, {"search_field_time": field,
            "start_date": min(times).date().isoformat(), "end_date": at.date().isoformat(),
            name_field: sorted(records)}, deadline))
        
        found = {record["plan_sn" if path == api.PLAN_PATH else "order_sn"] for record in output}
        if not set(records).issubset(found):
            raise HTTPException(503, "已有采购单据未读取完整，请核对原单")
    return refreshed_plans, refreshed_orders


def add_evidence(rows, plans, orders, at, api):
    for row in rows:
        context = row.pop("supply_context")
        scope = lambda sid: "shop" if str(sid or "").strip() == row["plan_sid"] else "public"
        authorized = lambda sid: str(sid or "").strip() == row["plan_sid"] or (
            context["public"] and str(sid or "").strip() in ("", "0"))
        for plan in plans:
            if plan.get("sku") == row["local_sku"] and authorized(plan.get("sid")) and (
                    api.integer(plan.get("status")) is None and str(plan.get("status")) not in ("-2", "-3")):
                raise HTTPException(503, "已有采购计划状态异常，请核对原单")
        relevant_plans = {p["plan_sn"]: p for p in plans if p.get("sku") == row["local_sku"] and authorized(p.get("sid"))
                          and str(p.get("status")) in ("2", "-2", "121")}
        physical, unfinished = {}, []
        for order in orders:
            status = api.integer(order.get("status"))
            if status is None and str(order.get("status")) != "-1":
                raise HTTPException(503, "已有采购单状态异常，请核对原单")
            if status not in ACTIVE_ORDERS | {9} or str(order.get("sub_status") or "0") == "7":
                continue
            items = order.get("item_list")
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise HTTPException(503, "已有采购明细未读取完整，请核对原单")
            for item in items:
                if not authorized(item.get("sid")) or str(item.get("is_delete", "0")) != "0":
                    continue
                linked = set(api.refs(item)) & set(relevant_plans)
                known = any(item.get("sku") == child["sku"] and order["order_sn"] in order_refs(child["purchase_order_sn"])
                            for child in context["children"])
                if item.get("sku") != row["local_sku"] and not linked and not known:
                    continue
                key = (order["order_sn"], item.get("id"))
                if key in physical:
                    raise HTTPException(503, "当前采购物理明细重复，请核对原单")
                physical[key] = {"order": order, "item": item, "linked": linked}
        consumed = set()
        for sn, plan in relevant_plans.items():
            processes = [p for p in context["processes"] if p["purchase_plan_sn"] == sn]
            recipe = [child for child in context["children"] if child["ptp_id"] in {p["ptp_id"] for p in processes}]
            linked = [(key, value) for key, value in physical.items() if sn in value["linked"] or any(
                value["item"].get("sku") == child["sku"] and key[0] in order_refs(child["purchase_order_sn"]) for child in recipe)]
            if plan.get("is_combo") != 1 or not linked:
                continue
            amount, entered, valid = api.integer(plan.get("quantity_plan")), None, len(processes) == 1
            children = [child for child in context["children"] if valid and child["ptp_id"] == processes[0]["ptp_id"]]
            synced = api.stamp(processes[0]["sync_time"]) if valid else None
            valid = (valid and synced is not None and synced <= at + timedelta(minutes=1) and at-synced <= timedelta(hours=36)
                     and bool(children) and amount is not None and len({child["sku"] for child in children}) == len(children))
            problems = []
            if len(processes) != 1: problems.append(f"对应加工计划应为1条，实际{len(processes)}条")
            elif synced is None: problems.append("加工资料同步时间未取得")
            elif synced > at + timedelta(minutes=1): problems.append("加工资料同步时间晚于当前核对时间")
            elif at-synced > timedelta(hours=36): problems.append(f"加工资料同步截至 {synced:%Y-%m-%d %H:%M:%S}，已超过36小时")
            if not children: problems.append("加工子件配比未取得")
            elif len({child["sku"] for child in children}) != len(children): problems.append("加工子件SKU重复")
            if amount is None: problems.append("计划采购套数缺失或不是非负整数")
            coverage = []
            for child in children:
                rate = api.integer(child["group_rate_count"])
                names = order_refs(child["purchase_order_sn"])
                sources = [(key, value) for key, value in physical.items() if value["item"].get("sku") == child["sku"]
                           and (key[0] in names if names else sn in value["linked"])]
                values = [[api.integer(value["item"].get(k)) for k in ("quantity_real", "quantity_entry", "quantity_return")]
                          for key, value in sources]
                purchased = api.integer(child["quantity_purchase_real"])
                if (amount is None or not rate or not values or any(key in consumed for key,value in sources)
                        or any(None in value for value in values) or purchased != amount * rate
                        or sum(value[0]-value[2] for value in values) != amount * rate):
                    valid = False
                    if not rate: reason = "配比缺失或不是正整数"
                    elif not values: reason = "未取得关联采购明细"
                    elif any(key in consumed for key, value in sources): reason = "同一采购明细已计入另一加工计划"
                    elif any(None in value for value in values): reason = "实购、入库或退货数量缺失或格式异常"
                    else: reason = "采购数量与计划套数×配比不一致"
                    problems.append(f"子件 {child['sku']}：{reason}")
                    continue
                coverage.append(sum(value[1] for value in values) // rate)
                consumed.update(key for key, value in sources)
            if valid:
                entered = min(amount, min(coverage))
            pending = amount-entered if valid else None
            if pending == 0:
                continue
            consumed.update(key for key, value in linked)
            names = sorted({key[0] for key, value in linked})
            created = min(api.required_time(value["order"].get("create_time"), "组合采购单创建", at) for key,value in linked)
            order_times = [api.required_time(value["order"]["order_time"], "采购下单", at) if value["order"].get("order_time") else None for key, value in linked]
            unfinished.append({"scope": scope(plan.get("sid")), "kind": "order", "unit": "套", "plan_sn": sn,
                "order_sn": " / ".join(names), "pending_qty": pending, "entered_qty": entered,
                "created_at": api.display_time(created), "order_time": api.display_time(min(order_times)) if all(order_times) else None,
                "status_text": "组合采购中·子件未完成",
                "note": ("按本批加工配比核对；子件尚未全部入库，非可用成品。" if valid else "组合采购主品数量待核；" + "；".join(problems) + "。")
                    + " 关联采购单时间取最早值；计划创建 " + str(plan.get("create_time") or "待核")
                    + "。子件：" + "、".join(str(value["item"].get("sku")) + "=" + str(value["item"].get("quantity_real")) for key, value in linked)})
        grouped = defaultdict(list)
        for key, value in physical.items():
            if key in consumed or value["item"].get("sku") != row["local_sku"] or api.integer(value["order"].get("status")) == 9:
                continue
            grouped[(key[0], scope(value["item"].get("sid")))].append(value)
        for (sn, origin), values in grouped.items():
            order = values[0]["order"]
            amounts, entries = [], []
            for value in values:
                item = value["item"]
                real, entry, returned, receive = [api.integer(item.get(k)) for k in ("quantity_real", "quantity_entry", "quantity_return", "quantity_receive")]
                if None in (real, entry, returned):
                    amount = None
                elif api.integer(order.get("status")) == 2:
                    amount = max(receive, real-entry-returned, 0) if receive is not None else None
                else:
                    amount = max(api.integer(item.get("quantity_plan")) or 0, real-entry-returned, 0)
                amounts.append(amount)
                entries.append(entry)
            pending = None if None in amounts else sum(amounts)
            if pending == 0:
                continue
            names = sorted({name for value in values for name in api.refs(value["item"])})
            unfinished.append({"scope": origin, "kind": "order", "unit": "件", "plan_sn": names[0] if len(names) == 1 else None,
                "order_sn": sn, "pending_qty": pending, "entered_qty": None if None in entries else sum(entries),
                "created_at": api.display_time(api.required_time(order.get("create_time"), "采购单创建", at)),
                "order_time": api.display_time(api.required_time(order["order_time"], "采购下单", at)) if order.get("order_time") else None,
                "status_text": order.get("status_text") or "采购状态待核",
                "note": ("实购、入库、退货或待收货数量缺失或格式异常，请核实领星原采购单"
                         if pending is None else "店铺归属待核，不计入本店数量" if origin == "public" else "未完成数量含待到货或待入库")})
        linked_plans = {sn for value in physical.values() for sn in value["linked"]}
        for sn, plan in relevant_plans.items():
            if str(plan.get("status")) not in ("2", "121"):
                continue
            origin = scope(plan.get("sid"))
            if sn in linked_plans:
                direct = [value for value in physical.values() if sn in value["linked"] and value["item"].get("sku") == row["local_sku"]]
                amounts = [api.integer(value["item"].get("quantity_real")) for value in direct]
                if plan.get("is_combo") != 1 and (None in amounts or not amounts or sum(amounts) < (api.integer(plan.get("quantity_plan")) or 0)):
                    unfinished.append({"scope":origin,"kind":"plan","unit":"件","plan_sn":sn,"order_sn":None,
                        "pending_qty":None,"entered_qty":None,"created_at":api.display_time(api.required_time(plan.get("create_time"),"采购计划创建",at)),
                        "order_time":None,"status_text":"采购计划部分转单待核","note":"已有采购单未覆盖计划原量，未转单余额待核，不重复累加计划全量"})
                continue
            unfinished.append({"scope": origin, "kind": "plan", "unit": "套" if plan.get("is_combo") == 1 else "件",
                "plan_sn": sn, "order_sn": None, "pending_qty": api.integer(plan.get("quantity_plan")), "entered_qty": 0,
                "created_at": api.display_time(api.required_time(plan.get("create_time"), "采购计划创建", at)),
                "order_time": None, "status_text": plan.get("status_text") or "待采购",
                "note": "尚未转采购单；店铺归属待核" if origin == "public" else "尚未转采购单"})
        row["in_progress_purchases"] = sorted(unfinished, key=lambda value: (value["created_at"] or "", value["plan_sn"] or "", value["order_sn"] or ""))
        fresh = row.pop("supply_fresh")
        source_error = row.pop("supply_error", None)
        uncertain = [value for value in unfinished if value["pending_qty"] is None]
        row["supply_status"] = "unknown" if not fresh or uncertain else "complete"
        if row["supply_status"] == "unknown":
            details = [source_error] if source_error else []
            for value in uncertain:
                documents = " / ".join(str(value[key]) for key in ("plan_sn", "order_sn") if value.get(key))
                details.append(f"{documents or '原单编号未取得'}：{value['note']}")
            row["status"], row["note"] = "unknown", "；".join(details) or "采购同步资料未核实，请刷新后重新核对"
