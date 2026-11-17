"""Authorized purchase/shipping response evidence, separate from stock quantities."""
from datetime import datetime, timedelta

from sqlalchemy import text

from restock_board.purchase_action_source import load_source
from restock_board.queries import fetch_shipping_for_listing_sku
from restock_board.weekly_focus_evidence import recent


def read_supply_response(conn, db, user, offer, *, now):
    result = dict(complete=False, fresh=False, responseTaken=None,
                  scope="shop_local_sku", offerAttribution=False, asOf=None)
    watermarks = []
    for table, key in (("erp_purchase_plan_sync_state", "purchase_plans_incremental"),
                       ("erp_purchase_order_sync_state", "purchase_orders_incremental")):
        value = conn.execute(text(f"SELECT last_success_end_time FROM {table} WHERE sync_key=:key"),
                             {"key": key}).scalar()
        if not recent(value, now, hours=24):
            return {**result, "reason": "采购同步水位缺失或过期"}
        watermarks.append(str(value))
    source = load_source(conn, db, user,
                         {"sid": offer["sid"], "local_sku": offer.get("localSku")})
    if source["truncated"]:
        return {**result, "reason": "采购记录超出读取范围"}
    
    
    if not source["public_allowed"]:
        return {**result, "reason": "公共采购证据不在当前授权范围，无法确认未采购"}
    active = any(p["status"] == "待采购" for p in source["plans"])
    known_plans = {"待采购", "已完成", "已作废"}
    if any(p["status"] not in known_plans for p in source["plans"]):
        return {**result, "reason": "采购计划状态待核"}
    for order in source["orders"]:
        status = order["purchase_status"]
        if status in {"待提交", "待下单", "待到货"}:
            active = True
        elif status not in {"已完成", "已作废"}:
            return {**result, "reason": "采购单状态待核"}
    shipments = fetch_shipping_for_listing_sku(conn, sid=offer["sid"],
        local_sku=offer.get("localSku"), seller_sku=offer["sellerSku"])
    if len(shipments) >= 50:
        return {**result, "reason": "发货记录可能截断"}
    for row in shipments:
        status = row.get("sp_status")
        if status in {"CANCELED", "REJECTED"}:
            continue
        if status == "PENDING":
            active = True
            continue
        try:
            created = datetime.fromisoformat(str(row.get("plan_date")))
        except (TypeError, ValueError):
            return {**result, "reason": "发货计划日期待核"}
        if created.date() > now.date():
            return {**result, "reason": "发货计划日期异常"}
        if created.date() >= now.date() - timedelta(days=13):
            active = True
        elif status != "APPROVED":
            return {**result, "reason": "发货计划状态待核"}
    
    
    
    return {**result, "complete": True, "fresh": True, "asOf": min(watermarks),
            "responseTaken": active, "responseBasis": "synced_records",
            "externalExecutionVerified": False, "checkedAt": now.isoformat(),
            "shippingSyncVerified": False,
            "note": "按已同步采购及发货记录判断；同步可能延迟，执行前请核对实际单据。",
            "reason": "已有采购或近期发货响应" if active else "已同步记录中未见采购或近期发货响应"}
