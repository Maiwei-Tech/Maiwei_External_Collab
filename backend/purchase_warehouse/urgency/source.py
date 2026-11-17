"""只读 ERP 同步表；搜索必须包含尚未到货的 PO。"""
from purchase_warehouse.qc.source import _rows


def search_orders(q: str, offset: int = 0, limit: int = 20):
    term = q.strip().replace("=", "==").replace("%", "=%").replace("_", "=_")
    return _rows("""
        SELECT o.order_sn, o.supplier_name, o.create_time, o.status_text,
               o.ware_house_name
        FROM erp_purchase_orders o
        WHERE o.order_sn LIKE :q ESCAPE '='
           OR EXISTS (
             SELECT 1 FROM erp_purchase_order_items i
             WHERE i.order_sn = o.order_sn AND i.is_deleted = 0
               AND i.sku LIKE :q ESCAPE '='
           )
        ORDER BY o.create_time DESC, o.order_sn DESC
        LIMIT :n OFFSET :offset
    """, {"q": f"%{term}%", "n": limit + 1, "offset": offset})


def order_items(order_sns):
    if not order_sns:
        return []
    return _rows("""
        SELECT i.order_sn, i.sku, i.product_name, i.quantity_real,
               i.quantity_entry, i.quantity_receive, o.status_text,
               o.supplier_name, o.create_time
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.order_sn IN :sns AND i.is_deleted = 0
        ORDER BY i.order_sn, i.item_id
    """, {"sns": sorted(set(order_sns))}, expanding=("sns",))
