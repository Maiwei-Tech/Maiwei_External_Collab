"""Global catalogue procurement facts; lifetime classification is not a quantity rule."""
from collections import defaultdict
from datetime import timedelta
import json
import time

from fastapi import HTTPException
from sqlalchemy import bindparam, cast, or_, text

from . import purchase_actions as service
from . import purchase_plan_check as live
from .arrival_compensation_source import complete_sync_summary, integer, refs
from .purchase_action_models import PurchaseAction

LABELS = {"first_pending": "新品待第一次采购", "planned": "已有首采计划或采购流程", "ordered": "采购中",
          "purchased": "已完成首次采购", "unknown": "首采状态待核"}
CANCELLED = {-3, -1, 122, 124}
ACTIVE_ORDERS = {1, 2, 3, 121}


def product_key(row):
    return integer(row.get("product_id")), str(row.get("sku") or row.get("local_sku") or "").strip()


def read_facts(conn, catalogs):
    skus = sorted({row["local_sku"] for row in catalogs})
    query = text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ plan_sn,product_id,sku,sid,wid,quantity_plan,
        status,status_text,is_combo,create_time,source_update_time AS update_time FROM erp_purchase_plans WHERE sku IN :skus LIMIT 2001""").bindparams(bindparam("skus", expanding=True))
    plans = [dict(row) for row in conn.execute(query, {"skus": skus}).mappings()]
    query = text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ i.order_sn,i.item_id,i.product_id,i.sku,i.sid,i.plan_sn,
        i.relation_purchase_plan_json,i.quantity_plan,i.quantity_real,i.quantity_receive,i.quantity_entry,
        o.status,o.status_text,o.sub_status,o.create_time,o.order_time,o.source_update_time AS update_time FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn=i.order_sn WHERE i.sku IN :skus
          AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0 AND COALESCE(o.sub_status,0)<>7 LIMIT 2001""").bindparams(bindparam("skus", expanding=True))
    physical = [dict(row) for row in conn.execute(query, {"skus": skus}).mappings()]
    if len(plans) > 2000 or len(physical) > 2000: raise HTTPException(503, "本批采购历史超出核对范围，请减少选品")
    keys = {(row["product_id"], row["local_sku"]) for row in catalogs}
    parent_sns = {row["plan_sn"] for row in plans if integer(row.get("is_combo")) == 1 and row.get("status") in {-2,2,121}
                  and row.get("plan_sn") and product_key(row) in keys}
    if len(parent_sns) > 100: raise HTTPException(503, "组合采购来源过多，请逐品核对")
    if parent_sns:
        params = {f"p{index}": sn for index, sn in enumerate(sorted(parent_sns))}
        linked = " OR ".join(f"(i.plan_sn=:p{index} OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_QUOTE(:p{index})) OR JSON_CONTAINS(i.relation_purchase_plan_json,JSON_OBJECT('plan_sn',:p{index})))" for index in range(len(params)))
        extra = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */ i.order_sn,i.item_id,i.product_id,i.sku,i.sid,i.plan_sn,
            i.relation_purchase_plan_json,i.quantity_plan,i.quantity_real,i.quantity_receive,i.quantity_entry,
            o.status,o.status_text,o.sub_status,o.create_time,o.order_time,o.source_update_time AS update_time FROM erp_purchase_order_items i
            JOIN erp_purchase_orders o ON o.order_sn=i.order_sn WHERE i.is_deleted=0
              AND COALESCE(i.source_is_delete,0)=0 AND o.status IN (1,2,3,121) AND COALESCE(o.sub_status,0)<>7
              AND ("""+linked+") LIMIT 1001"), params).mappings().all()
        if len(extra) > 1000: raise HTTPException(503, "组合子件采购超出核对范围")
        physical.extend(dict(row) for row in extra)
    orders = {}
    for row in physical:
        item = dict(row, id=row["item_id"], relation_purchase_plan=list(refs(row.get("relation_purchase_plan_json"))), is_delete=0)
        order = orders.setdefault(row["order_sn"], {key: row[key] for key in ("order_sn", "status", "status_text", "sub_status", "create_time", "order_time", "update_time")})
        order.setdefault("item_list", {})[row["item_id"]] = item
    for order in orders.values(): order["item_list"] = list(order["item_list"].values())
    for row in plans + list(orders.values()): row["_mirror"] = True
    return plans, list(orders.values())


def watermark(conn, at, *, max_age=timedelta(minutes=90)):
    values = []
    for table, key, plan in (("erp_purchase_plan_sync_state", "purchase_plans_incremental", True),
                             ("erp_purchase_order_sync_state", "purchase_orders_incremental", False)):
        rows = conn.execute(text(f"SELECT last_success_end_time,last_run_summary FROM {table} WHERE sync_key=:key LIMIT 2"), {"key": key}).all()
        stamp = live.stamp(rows[0][0]) if len(rows) == 1 else None
        if stamp is None or stamp > at+timedelta(minutes=1) or (max_age is not None and at-stamp > max_age) or not complete_sync_summary(rows[0][1], plan=plan):
            raise HTTPException(503, "采购同步尚未完整追平，请稍后重新核对")
        values.append(stamp)
    return min(values)


def scope_actions(db, query, skus):
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import JSONB
        return query.filter(or_(*(cast(PurchaseAction.payload["request"]["data"], JSONB).contains([{"sku": sku}]) for sku in sorted(set(skus)))))
    return query


def pending(db, user, skus, exclude_id=None, *, internal=False):
    query = db.query(PurchaseAction).filter(PurchaseAction.kind == "plan", or_(PurchaseAction.status.in_(("checking", "running", "unknown")),
        (PurchaseAction.owner_id == user.id) & (PurchaseAction.status == "prepared")))
    rows = scope_actions(db,query,skus).order_by(PurchaseAction.updated_at.desc()).limit(1001).all()
    if len(rows) > 1000: raise HTTPException(503, "未决采购操作范围过大，请联系管理员核对")
    own, blocked = [], False
    for action in rows:
        data = ((action.payload or {}).get("request") or {}).get("data") or []
        sources = (action.identity or {}).get("targets", [action.identity or {}])
        touched = {str(item.get("sku") or item.get("local_sku") or "").strip() for item in data+sources if isinstance(item, dict)}
        if not touched & set(skus): continue
        if action.id == exclude_id and action.owner_id == user.id and (action.payload or {}).get("catalog_batch") is True:
            if action.status == "prepared" or internal and action.status == "checking": continue
        if action.owner_id == user.id and (action.payload or {}).get("catalog_batch") is True:
            own.append(dict(id=action.id, status=action.status))
        if action.status in {"checking", "running", "unknown"}: blocked = True
    return own, blocked


def first_state(plans, orders, key, coverage=False):
    found_plans = [row for row in plans if product_key(row) == key and row.get("status") not in CANCELLED]
    exact = [(order, item) for order in orders for item in order.get("item_list", []) if product_key(item) == key
             and str(item.get("is_delete", "0")) == "0" and order.get("status") not in CANCELLED
             and str(order.get("sub_status") or "0") != "7"]
    if any(order.get("status") == 9 and (integer(item.get("quantity_real")) or 0) > 0 for order, item in exact): return "purchased"
    if any(order.get("status") == 2 and (integer(item.get("quantity_real")) or 0) > 0 for order, item in exact): return "ordered"
    if found_plans or exact: return "planned"
    return "first_pending" if coverage else "unknown"


def merge_rows(existing, changed, key):
    result = {row[key]: row for row in existing}
    for row in changed:
        old = result.get(row[key])
        if old is not None and old != row:
            old_time, new_time = live.stamp(old.get("update_time")), live.stamp(row.get("update_time"))
            if old_time is None or new_time is None:
                raise HTTPException(503, "采购来源更新时间待核，请重新核对")
            if old_time > new_time: continue
            if old_time == new_time and not old.get("_mirror"):
                raise HTTPException(503, "采购来源在核对期间变化，请重新核对")
            if old_time == new_time and old.get("status") != row.get("status"):
                raise HTTPException(503, "采购同步与实时状态不一致，请重新核对")
        result[row[key]] = row
    return list(result.values())


def refresh(post, plans, orders, catalogs, since, at):
    """Refresh known active IDs plus bounded source changes; extra lifetime read is optional."""
    deadline = time.monotonic()+60
    for path, field, key in ((live.PLAN_PATH, "creator_time", "plan_sn"), (live.ORDER_PATH, "create_time", "order_sn")):
        data = plans if path == live.PLAN_PATH else orders
        active = [row for row in data if row.get("status") in ({2, 121} if path == live.PLAN_PATH else ACTIVE_ORDERS)]
        if active:
            if len(active) > 500: raise HTTPException(503, "未完成采购超过实时核对上限")
            times = [live.stamp(row.get("create_time")) for row in active]
            if any(stamp is None or stamp > at+timedelta(minutes=1) for stamp in times): raise HTTPException(503, "当前采购创建时间待核")
            rows = live.live_pages(post, path, {"start_date": min(times).strftime("%Y-%m-%d"), "end_date": at.strftime("%Y-%m-%d"),
                "search_field_time": field, "plan_sns" if path == live.PLAN_PATH else "order_sn": [row[key] for row in active]}, deadline)
            if {row[key] for row in rows} != {row[key] for row in active}: raise HTTPException(503, "现有采购单未完整回读")
            data = merge_rows(data, rows, key)
        for dimension in (field, "update_time"):
            start = (since-timedelta(seconds=60)).strftime("%Y-%m-%d %H:%M:%S" if dimension == "update_time" else "%Y-%m-%d")
            end = at.strftime("%Y-%m-%d %H:%M:%S" if dimension == "update_time" else "%Y-%m-%d")
            rows = live.live_pages(post, path, {"start_date": start, "end_date": end, "search_field_time": dimension}, deadline)
            data = merge_rows(data, rows, key)
        if path == live.PLAN_PATH: plans = data
        else: orders = data
    coverage = {row["product_id"]: False for row in catalogs}
    recent = [row for row in catalogs if live.stamp(row.get("created_at")) is not None and timedelta(0) <= at-live.stamp(row["created_at"]) <= timedelta(days=7)]
    if recent:
        start = min(live.stamp(row["created_at"]) for row in recent).strftime("%Y-%m-%d")
        try:
            historical = []
            for path, field in ((live.PLAN_PATH, "creator_time"), (live.ORDER_PATH, "create_time")):
                historical.append(live.live_pages(post, path, {"start_date": start, "end_date": at.strftime("%Y-%m-%d"), "search_field_time": field}, deadline))
            plans = merge_rows(plans, historical[0], "plan_sn")
            orders = merge_rows(orders, historical[1], "order_sn")
            coverage.update({row["product_id"]: True for row in recent})
        except HTTPException:
            
            pass
    return plans, orders, coverage


def summarize(catalog, target, plans, orders, visible_sids, coverage, blocked=False):
    key = catalog["product_id"], catalog["local_sku"]
    own_plans, own_orders, issues = [], [], []
    for plan in plans:
        if plan.get("status") in CANCELLED: continue
        sku = str(plan.get("sku") or "").strip()
        if sku != key[1]:
            if sku.casefold() == key[1].casefold() or integer(plan.get("product_id")) == key[0]:
                issues.append("采购记录SKU与当前产品登记不一致，请核对来源")
            continue
        if product_key(plan) != key: issues.append("同SKU采购记录的产品ID不一致或缺失")
        elif type(plan.get("status")) is not int or plan.get("status") not in {-2, 2, 121} or not plan.get("plan_sn"): issues.append("采购计划状态或编号待核")
        else: own_plans.append(plan)
    plan_sns = {row["plan_sn"] for row in own_plans}
    for order in orders:
        if order.get("status") in CANCELLED or str(order.get("sub_status") or "0") == "7": continue
        items = order.get("item_list")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            issues.append("采购单明细读取不完整")
            continue
        for item in items:
            if str(item.get("is_delete", "0")) != "0": continue
            sku = str(item.get("sku") or "").strip()
            if sku != key[1] and (sku.casefold() == key[1].casefold() or integer(item.get("product_id")) == key[0]):
                issues.append("采购单SKU与当前产品登记不一致，请核对来源")
                continue
            linked = set(live.refs(item)) & plan_sns
            if sku != key[1] and not linked: continue
            if sku == key[1] and product_key(item) != key: issues.append("同SKU采购单的产品ID不一致或缺失")
            elif type(order.get("status")) is not int or order.get("status") not in {1, 2, 3, 9, 121} or not order.get("order_sn"): issues.append("采购单状态或编号待核")
            else: own_orders.append((order, item, linked, sku != key[1]))
    current = any(row["status"] in {2, 121} for row in own_plans) or any(order["status"] in ACTIVE_ORDERS for order, _, _, _ in own_orders)
    hidden = any(str(row.get("sid") or "0") not in visible_sids for row in own_plans) or any(str(item.get("sid") or "0") not in visible_sids for _, item, _, _ in own_orders)
    roots = {}
    for row in own_plans:
        if str(row.get("sid") or "0") in visible_sids:
            roots[row["plan_sn"]] = dict(plan_sn=row["plan_sn"], quantity=integer(row.get("quantity_plan")), created_at=str(row.get("create_time") or "") or None, status_text=str(row.get("status_text") or ""), orders=[])
    seen = set()
    for order, item, linked, component in own_orders:
        if str(item.get("sid") or "0") not in visible_sids or (order["order_sn"], item.get("id")) in seen: continue
        seen.add((order["order_sn"], item.get("id")))
        root_sn = next((sn for sn in sorted(linked) if sn in roots), None)
        root_key = root_sn or "order:"+order["order_sn"]
        entry = roots.setdefault(root_key, dict(plan_sn=None, quantity=None, created_at=None, status_text="已有采购流程", orders=[]))
        entry["orders"].append(dict(order_sn=order["order_sn"], quantity=None if component else integer(item.get("quantity_real") if item.get("quantity_real") is not None else item.get("quantity_plan")),
            order_time=str(order.get("order_time") or "") or None, created_at=str(order.get("create_time") or "") or None,
            status_text=("组合子件·" if component else "")+str(order.get("status_text") or "")))
    state = "unknown" if issues else first_state(own_plans, orders, key, coverage)
    fingerprint = service.digest(json.loads(json.dumps([key, catalog["operator"], target.plan_sid, sorted(own_plans, key=lambda row: row["plan_sn"]),
        sorted([(order["order_sn"], order["status"], item) for order, item, _, _ in own_orders], key=lambda row: (row[0], str(row[2].get("id")))), issues, blocked], default=str)))
    return dict(identity={"source_kind": "catalog", "product_id": key[0], "local_sku": key[1]}, plan_sid=target.plan_sid,
        status="unknown" if issues or blocked else "existing" if current else "clear", fingerprint=fingerprint,
        first_purchase_status=state, first_purchase_label=LABELS[state], purchases=list(roots.values()), hidden_history_exists=hidden,
        note="；".join(issues) if issues else "存在结果未决的同商品采购操作，请恢复原回执核实" if blocked else
            "其他店铺或公共采购已存在；仅展示当前授权店铺的单据" if hidden else
            "已核对当前未完成采购；子件数量不折为母品，首采历史待核不改变手填数量" if state == "unknown" else "按当前登记商品和全局采购事实核对，未改变采购数量")


def receipt_gaps(db, catalogs, plans):
    """A successful Portal receipt is never absence while ERP list visibility lags."""
    skus = {row["local_sku"] for row in catalogs}
    query = db.query(PurchaseAction).filter(PurchaseAction.kind == "plan", PurchaseAction.status == "success")
    actions = scope_actions(db,query,skus).order_by(PurchaseAction.updated_at.desc()).limit(1001).all()
    if len(actions) > 1000: raise HTTPException(503, "采购成功回执超出核对范围，请联系管理员核实")
    known = {row.get("plan_sn"): row for row in plans if row.get("plan_sn")}
    gaps = defaultdict(list)
    for action in actions:
        payload = action.payload or {}
        touched = {item.get("sku") for item in (payload.get("request") or {}).get("data", []) if isinstance(item, dict)} & skus
        if not touched: continue
        sns = (action.result or {}).get("plan_sns")
        for catalog in catalogs:
            sku = catalog["local_sku"]
            if sku not in touched: continue
            
            matched = [known[sn] for sn in sns if sn in known and product_key(known[sn]) == (catalog["product_id"], sku)] if isinstance(sns, list) else []
            all_cancelled = bool(sns) and isinstance(sns, list) and all(sn in known and known[sn].get("status") in CANCELLED for sn in sns)
            if matched or all_cancelled: continue
            gaps[(catalog["product_id"], sku)].append(service.digest([action.id, action.updated_at.isoformat(), sns]))
    return gaps


def check(api, body, user, db, *, internal=False):
    from . import catalog_purchase_source as source
    catalogs = []
    with api._get_engine().connect() as conn:
        allowed = api._resolve_user_sid_filter(user, db, conn, None)
        resolved = source.resolve_batch(conn, db, user, body.targets)
        for target, row in zip(body.targets, resolved):
            if target.plan_sid:
                source.destination(conn, allowed, target.plan_sid, row["operator"])
            if target.exclude_action_id:
                action = service.authorized_action(db, target.exclude_action_id, user.id)
                items = (action.payload or {}).get("catalog_items") or []
                if (action.payload or {}).get("catalog_batch") is not True or not any(
                        (item.get("product_id"), item.get("local_sku"), item.get("plan_sid")) == (target.product_id, target.local_sku, target.plan_sid) for item in items):
                    raise HTTPException(403, "原采购操作与本次登记商品不匹配")
            catalogs.append(row)
        keys = [(row["product_id"], row["local_sku"]) for row in catalogs]
        if len(set(keys)) != len(keys): raise HTTPException(422, "同一登记商品不能重复选入本批")
        if len({row["operator"] for row in catalogs}) != 1: raise HTTPException(422, "同批请选择同一运营的商品")
        visible_sids = {row["sid"] for row in source.shops(conn, allowed)}
        try:
            at = live.stamp(service.now())
            since = watermark(conn, at, max_age=None)
            sync_warning = (f"采购数据同步截至 {since:%Y-%m-%d %H:%M}，已超过90分钟；请留意已有采购，仍可继续提交。"
                            if at-since > timedelta(minutes=90) else "")
            plans, orders = read_facts(conn, catalogs)
        except Exception as error:
            if isinstance(error, HTTPException) and error.status_code != 503: raise
            return unavailable(body.targets, str(error.detail) if isinstance(error, HTTPException) else "采购来源暂不可读取，请重新核对")
    try:
        plans, orders, coverage = refresh(api.post_lingxing, plans, orders, catalogs, since, at)
        gaps = receipt_gaps(db, catalogs, plans)
        rows = []
        for catalog, target in zip(catalogs, body.targets):
            _, blocked = pending(db, user, [catalog["local_sku"]], target.exclude_action_id, internal=internal)
            row = summarize(catalog, target, plans, orders, visible_sids, coverage[catalog["product_id"]], blocked)
            row["sync_warning"] = sync_warning
            missing = gaps.get((catalog["product_id"], catalog["local_sku"]))
            if missing:
                row.update(status="unknown", first_purchase_status="unknown", first_purchase_label=LABELS["unknown"], hidden_history_exists=True,
                    note="已有采购成功回执，领星单品计划尚未完整回读；请稍后核对，勿重复创建")
                row["fingerprint"] = service.digest([row["fingerprint"], missing])
            rows.append(row)
        return {"checked_at": service.now().isoformat(sep=" "), "rows": rows}
    except Exception as error:
        if isinstance(error, HTTPException) and error.status_code != 503: raise
        return unavailable(body.targets, str(error.detail) if isinstance(error, HTTPException) else "采购来源暂不可读取，请重新核对")


def unavailable(targets, note):
    return {"checked_at": service.now().isoformat(sep=" "), "rows": [dict(identity={"source_kind":"catalog", "product_id":item.product_id,"local_sku":item.local_sku},
        plan_sid=item.plan_sid,status="unknown",fingerprint=service.digest([item.product_id,item.local_sku,item.plan_sid,"unavailable"]),
        first_purchase_status="unknown",first_purchase_label=LABELS["unknown"],purchases=[],hidden_history_exists=False,note=note) for item in targets]}
