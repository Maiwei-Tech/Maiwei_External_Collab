"""Read-only PO evidence; never infer arrival from a completed PP plan."""
import json
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


def plan_refs(value):
    """Accept explicit plan_sn fields only, never arbitrary JSON substring matches."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return set()
    if isinstance(value, list):
        return set().union(*(plan_refs(item) for item in value))
    if isinstance(value, dict):
        return {str(value["plan_sn"]).strip()} if value.get("plan_sn") else set()
    return set()


def qty(value):
    if value is None:
        return None
    try:
        number = int(value)
        return number if number >= 0 else None
    except (ValueError, TypeError):
        return None


def fetch_purchase_evidence(conn, *, local_sku, sid, plans):
    result = {"status": "unmatched", "items": [], "offer_attribution": False,
              "scope": "当前授权店铺SID＋本地SKU；非单offer归属",
              "note": "计划完成不代表采购到货；物流签收不代表入库。采购单关联待核。"}
    if not local_sku or not sid or not plans:
        return result
    refs = {str(p.get("plan_sn") or "") for p in plans} - {""}
    try:
        
        rows = conn.execute(text("""
            SELECT i.order_sn, i.item_id, i.plan_sn, i.relation_purchase_plan_json,
                   i.sku, i.sid, i.wid, i.ware_house_name,
                   i.quantity_real, i.quantity_receive, i.quantity_entry,
                   i.quantity_return, i.quantity_exchange,
                   o.status_text, o.status_shipped_text, o.synced_at
            FROM erp_purchase_order_items i
            JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
            WHERE i.sku = :sku AND i.sid = :sid AND i.is_deleted = 0
            ORDER BY o.create_time DESC, i.order_sn, i.item_id
            LIMIT 201
        """), {"sku": local_sku, "sid": str(sid)}).mappings().all()
        result["truncated"] = len(rows) > 200
        for row in rows[:200]:
            linked = ({str(row.get("plan_sn") or "")} | plan_refs(row.get("relation_purchase_plan_json"))) & refs
            if not linked:
                continue
            result["items"].append({
                "order_sn": row["order_sn"], "item_id": row["item_id"],
                "plan_sns": sorted(linked), "sku": row["sku"],
                "wid": row["wid"], "warehouse": row["ware_house_name"],
                "purchase_status": row["status_text"], "arrival_status": row["status_shipped_text"],
                "purchased": qty(row["quantity_real"]), "pending": qty(row["quantity_receive"]),
                "entered": qty(row["quantity_entry"]), "returned": qty(row["quantity_return"]),
                "exchanged": qty(row["quantity_exchange"]),
                "updated_at": str(row["synced_at"] or ""), "logistics": [],
                "signed_pending": None,
            })
        orders = sorted({item["order_sn"] for item in result["items"]})
        if orders:
            params = {f"o{i}": order for i, order in enumerate(orders)}
            placeholders = ",".join(":" + key for key in params)
            logistics = conn.execute(text(f"""
                SELECT order_sn, pol_id, logistics_company, logistics_order_no
                FROM erp_purchase_order_logistics
                WHERE is_deleted = 0 AND order_sn IN ({placeholders})
                ORDER BY order_sn, pol_id
            """), params).mappings().all()
            for item in result["items"]:
                item["logistics"] = [
                    {"id": r["pol_id"], "company": r["logistics_company"],
                     "tracking": r["logistics_order_no"], "status": "签收待核验",
                     "scope": "采购单级物流，未分配SKU数量"}
                    for r in logistics if r["order_sn"] == item["order_sn"]
                ]
            result["status"] = "available"
            result["note"] = "按计划关联采购单；国内物流不等于FBA头程。物流源未提供签收事实，签收数量不推算。"
        return result
    except SQLAlchemyError:
        return {**result, "status": "unavailable", "items": [], "note": "采购到货数据暂不可用，请重试；不是确认未采购或数量为0。"}
