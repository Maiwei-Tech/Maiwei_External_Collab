"""Bounded user-triggered ERP readback into existing mirrors; never creates orders or DDL."""
import time
from datetime import timedelta

from fastapi import HTTPException

from . import catalog_purchase_check as checks
from . import catalog_purchase_source as source
from . import purchase_actions as service


def persist(api, plans, orders):
    from erp_purchase_plans.sync import upsert_purchase_plan_rows
    from erp_purchase_orders.sync import upsert_purchase_orders
    engine = api._get_engine()
    if plans:
        upsert_purchase_plan_rows(engine, plans, initialize_schema=False)
    if orders:
        upsert_purchase_orders(engine, orders, initialize_schema=False)


def refresh(api, db, user, operator, search, page, page_size, first_purchase_status=None):
    at = service.now()
    actions = db.query(service.PurchaseAction).filter(service.PurchaseAction.kind == "plan",
        service.PurchaseAction.status == "success", service.PurchaseAction.created_at >= at - timedelta(days=30)) \
        .order_by(service.PurchaseAction.created_at.desc()).limit(1001).all()
    if len(actions) > 1000:
        raise HTTPException(503, "近期采购回执超出实时核对范围，请联系管理员核查")
    identities = {item["product_id"] for action in actions for item in action.payload.get("catalog_items", [])}
    if len(identities) > 5000:
        raise HTTPException(503, "近期采购商品超出实时核对范围，请联系管理员核查")
    with api._get_engine().connect() as conn:
        current, _ = source.queue_source(conn, db, user, operator, search, page, page_size, first_purchase_status)
        receipt_rows, total = source.queue_source(conn, db, user, operator, search, 1, 501, None, identities) if identities else ([], 0)
        if total > 500:
            raise HTTPException(503, "本次实时核对超过500个商品，请按运营或SKU缩小范围")
        catalogs = list({(r["product_id"], r["local_sku"]): r for r in current + receipt_rows}.values())
        if not catalogs:
            return None
        plans, orders = checks.read_facts(conn, catalogs)
        try:
            since = checks.watermark(conn, at, max_age=None)
        except HTTPException:
            since = checks.live.stamp(at - timedelta(days=1))
    wanted = {(r["product_id"], r["local_sku"]) for r in catalogs}
    wanted_skus = {sku.casefold() for _, sku in wanted}
    plan_sns = {r["plan_sn"] for r in plans}
    dates = [checks.live.stamp(r.get("create_time")) for r in plans + orders]
    for action in actions:
        touched = {(item["product_id"], item["local_sku"]) for item in action.payload.get("catalog_items", [])}
        if not touched & wanted:
            continue
        names = action.result.get("plan_sns")
        if not isinstance(names, list) or not names or any(not isinstance(sn, str) or not sn.startswith("PP") for sn in names):
            raise HTTPException(503, "门户成功回执缺少完整计划编号，请核查原提交")
        plan_sns.update(names)
        dates.append(checks.live.stamp(action.created_at))
    order_sns = {r["order_sn"] for r in orders}
    if len(plan_sns) > 500 or len(order_sns) > 500 or any(d is None for d in dates):
        raise HTTPException(503, "采购来源超出实时核对范围或创建时间缺失，请缩小范围核查")
    deadline, finished = time.monotonic() + 65, None

    def post(path, body, timeout=15):
        nonlocal finished
        if finished is not None:
            time.sleep(max(0, 3 - (time.monotonic() - finished)))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HTTPException(503, "实时核对超时，请保留原提交并稍后刷新")
        try:
            return api.post_lingxing(path, body, timeout=min(timeout, remaining))
        finally:
            finished = time.monotonic()

    latest = {checks.live.PLAN_PATH: {}, checks.live.ORDER_PATH: {}}
    for path, field, key, sns in ((checks.live.PLAN_PATH, "creator_time", "plan_sn", plan_sns),
                                  (checks.live.ORDER_PATH, "create_time", "order_sn", order_sns)):
        if sns:
            start = min(dates).strftime("%Y-%m-%d")
            rows = checks.live.live_pages(post, path, {"search_field_time": field, "start_date": start,
                "end_date": at.strftime("%Y-%m-%d"), "plan_sns" if key == "plan_sn" else "order_sn": sorted(sns)}, deadline)
            if {r[key] for r in rows} != sns:
                raise HTTPException(503, "原采购记录未完整实时回读，暂不能确认最新状态")
            latest[path].update({r[key]: r for r in rows})
        for dimension in (field, "update_time"):
            fmt = "%Y-%m-%d %H:%M:%S" if dimension == "update_time" else "%Y-%m-%d"
            rows = checks.live.live_pages(post, path, {"search_field_time": dimension,
                "start_date": (since - timedelta(seconds=60)).strftime(fmt), "end_date": at.strftime(fmt)}, deadline)
            for row in rows:
                old = latest[path].get(row[key])
                if old and (checks.live.stamp(row.get("update_time")) or since) < (checks.live.stamp(old.get("update_time")) or since):
                    continue
                latest[path][row[key]] = row
    changed_plans, changed_orders = [], []
    for row in latest[checks.live.PLAN_PATH].values():
        if str(row.get("sku") or "").casefold() not in wanted_skus:
            continue
        if checks.product_key(row) not in wanted:
            raise HTTPException(503, "实时采购商品身份不一致，请核查登记资料")
        if not str(row.get("status")).lstrip("-").isdigit() or checks.live.stamp(row.get("create_time")) is None:
            raise HTTPException(503, "实时采购计划状态或创建时间缺失，请稍后核查")
        changed_plans.append(row)
    for row in latest[checks.live.ORDER_PATH].values():
        items = row.get("item_list")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise HTTPException(503, "实时采购单明细未完整读取，请稍后核查")
        if any(checks.product_key(item) in wanted or set(checks.live.refs(item)) & plan_sns for item in items):
            item_ids = [checks.integer(item.get("id")) for item in items]
            if (not str(row.get("status")).lstrip("-").isdigit() or checks.live.stamp(row.get("create_time")) is None
                    or any(not value for value in item_ids) or len(set(item_ids)) != len(item_ids)):
                raise HTTPException(503, "实时采购单状态或明细身份不完整，请稍后核查")
            changed_orders.append(row)
    persist(api, changed_plans, changed_orders)
    return service.now().isoformat(sep=" ")
