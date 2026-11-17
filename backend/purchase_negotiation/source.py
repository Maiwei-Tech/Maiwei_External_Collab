from datetime import datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from erp_purchase_orders.db import get_engine


def read_lines(start, end, date_basis, extended=False, skus=None, wids=None):
    
    if date_basis not in ("create_time", "order_time"):
        raise ValueError("无效的日期口径")
    if skus is not None and (not isinstance(skus, (list, tuple, set)) or not skus or any(not isinstance(s, str) or not 0 < len(s) <= 255 for s in skus)):
        raise ValueError("无效的精确SKU范围")
    selected = sorted(set(skus)) if skus is not None else None
    if selected is not None and len(selected) > 100:
        raise ValueError("无效的精确SKU范围")
    if wids is not None and (not isinstance(wids, (list, tuple, set)) or any(type(w) is not int for w in wids)):
        raise ValueError("无效的采购仓库范围")
    warehouses = sorted(set(wids)) if wids is not None else [8905, 15287, 13964, 8868]
    if not warehouses or not set(warehouses) <= {8905, 15287, 13964, 8868}:
        raise ValueError("无效的采购仓库范围")
    sku_clause = "AND TRIM(i.sku) IN :skus" if selected is not None else ""
    extra = """, i.model,i.attribute_json,i.quantity_per_case,i.expect_arrive_time,
               i.quantity_entry,i.quantity_receive,i.quantity_return,i.quantity_exchange,
               o.shipping_price,o.shipping_currency,o.other_fee,o.other_currency,
               CASE WHEN JSON_VALID(i.raw_json) THEN JSON_UNQUOTE(JSON_EXTRACT(i.raw_json,'$.first_receive_time')) END AS first_receive_time,
               CASE WHEN JSON_VALID(i.raw_json) THEN JSON_UNQUOTE(JSON_EXTRACT(i.raw_json,'$.last_receive_time')) END AS last_receive_time""" if extended else ""
    sql = text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(15000) */ i.order_sn, i.item_id, i.sku, i.product_name, i.quantity_real,
               i.price, i.amount, i.tax_rate, i.wid, i.ware_house_name,
               o.supplier_id, o.supplier_name, o.purchase_currency, o.is_tax,
               o.order_time, o.create_time, o.status, o.status_text, o.synced_at {extra}
        FROM erp_purchase_orders o
        JOIN erp_purchase_order_items i ON i.order_sn = o.order_sn
        WHERE o.{date_basis} >= :start AND o.{date_basis} < :end
          AND COALESCE(TRIM(o.status_text), '') <> '已作废' AND i.is_deleted = 0
          AND i.wid IN :wids
          {sku_clause}
        ORDER BY o.{date_basis}, o.order_sn, i.item_id
        LIMIT 60001
    """).bindparams(bindparam("wids", expanding=True))
    if selected is not None:
        sql = sql.bindparams(bindparam("skus", expanding=True))
    try:
        with get_engine().connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            with conn.begin():
                conn.execute(text("SET TRANSACTION READ ONLY"))
                rows = [dict(r) for r in conn.execute(sql, {
                    "start": datetime.combine(start, time.min),
                    "end": datetime.combine(end + timedelta(days=1), time.min),
                    "wids": warehouses,
                    **({'skus': selected} if selected is not None else {}),
                }).mappings()]
                state = conn.execute(text("""SELECT last_success_end_time FROM
                    erp_purchase_order_sync_state WHERE sync_key='purchase_orders_incremental'""")).scalar()
    except SQLAlchemyError:
        raise HTTPException(503, "采购数据源暂不可用，请稍后重试") from None
    if len(rows) > 60000:
        raise HTTPException(422, "所选范围超过60000条明细，请缩短日期范围")
    return rows, state
