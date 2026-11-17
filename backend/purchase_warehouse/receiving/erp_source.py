"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text


from purchase_warehouse.source import get_source_engine, is_scannable_logistics

TABLE_ORDERS = "erp_purchase_orders"
TABLE_ITEMS = "erp_purchase_order_items"
TABLE_LOGISTICS = "erp_purchase_order_logistics"
logger = logging.getLogger(__name__)




_ITEM_COLS = f"""
    i.item_id,
    i.order_sn,
    o.custom_order_sn,
    o.supplier_id,
    o.supplier_name,
    o.opt_realname,
    i.product_id,
    i.product_name,
    i.sku,
    i.fnsku,
    COALESCE(i.wid, o.wid)                                        AS warehouse_id,
    COALESCE(NULLIF(i.ware_house_name, ''), o.ware_house_name)    AS warehouse_name,
    i.quantity_plan     AS quantity_expected,
    i.quantity_receive,
    i.quantity_real,
    i.quantity_entry,
    i.expect_arrive_time
"""


def _rows(sql: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    with get_source_engine().connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]


def unique_logistics_company(rows: List[Dict[str, Any]]) -> Optional[str]:
    """同一运单只接受一个非空公司；冲突、空值或超过现有列容量时不猜。"""
    names = {row["logistics_company"].strip() for row in rows
             if isinstance(row.get("logistics_company"), str)
             and row["logistics_company"].strip()}
    if len(names) != 1:
        return None
    name = next(iter(names))
    return name if len(name) <= 64 else None


def fetch_logistics_companies(logistics_nos) -> Dict[str, Optional[str]]:
    """精确运单号批量读物流表；有记录但公司为空/冲突仍保留 key，区别于查空。"""
    nos = list(dict.fromkeys(str(no).strip() for no in logistics_nos
                            if no and is_scannable_logistics(str(no))))
    if not nos:
        return {}
    params = {f"no_{i}": no for i, no in enumerate(nos)}
    placeholders = ", ".join(f":{name}" for name in params)
    rows = _rows(f"""
        SELECT l.logistics_order_no, l.logistics_company
          FROM {TABLE_LOGISTICS} l
         WHERE l.logistics_order_no IN ({placeholders})
           AND l.is_deleted = 0
    """, params)
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["logistics_order_no"]).strip(), []).append(row)
    return {no: unique_logistics_company(records) for no, records in grouped.items()}


def fetch_items_by_logistics(logistics_order_no: str) -> List[Dict[str, Any]]:
    """按快递单号查采购子项(SKU 级),供收货匹配。哨兵/空号直接返回空。

    ⚠️ 物流用 EXISTS 过滤而不是 join —— join 会让「多物流 × 多子项」笛卡尔展开,
    sku_count 翻倍。物流公司按本运单另取一次，避免逐 SKU 查和 LIMIT 1 掩盖冲突。
    """
    if not is_scannable_logistics(logistics_order_no):
        return []
    no = logistics_order_no.strip()
    sql = f"""
        SELECT {_ITEM_COLS},
               :no AS logistics_order_no
          FROM {TABLE_ITEMS} i
          JOIN {TABLE_ORDERS} o ON o.order_sn = i.order_sn
         WHERE i.is_deleted = 0
           AND EXISTS (SELECT 1
                         FROM {TABLE_LOGISTICS} l
                        WHERE l.order_sn = i.order_sn
                          AND l.logistics_order_no = :no
                          AND l.is_deleted = 0)
         ORDER BY i.order_sn, i.item_id
    """
    rows = _rows(sql, {"no": no})
    if rows:
        try:
            company = fetch_logistics_companies([no]).get(no)
        except Exception:
            
            logger.warning("receiving.logistics_company_unavailable")
            company = None
        for row in rows:
            row["logistics_company"] = company
    return rows


def fetch_logistics_by_order_sn(order_sn: str) -> List[Dict[str, Any]]:
    """按采购单号查它挂了哪些快递单 —— 手动录入 PO 时反查用。

    `caigoudan` 一单只留一条物流,所以旧口径下这里几乎总是恰好一条;新表是全量,
    一单挂 9 个快递单的都有。上层 `resolve_po_to_logistics` 遇到多条会让人去扫面单,
    不猜 —— 那才是正确的行为,只是以前数据不全,这个分支基本走不到。
    """
    sn = (order_sn or "").strip()
    if not sn:
        return []
    sql = f"""
        SELECT l.order_sn, l.logistics_order_no, l.logistics_company, l.pol_id
          FROM {TABLE_LOGISTICS} l
         WHERE l.order_sn = :sn
           AND l.is_deleted = 0
         ORDER BY l.pol_id
    """
    return _rows(sql, {"sn": sn})


def search_purchase_candidates(query: str, limit: int = 50) -> Dict[str, Any]:
    """只读候选，不按命中顺序替现场选择采购单。通配符按普通文字处理。"""
    query = (query or "").strip()
    if len(query) < 2 or len(query) > 100:
        raise ValueError("请输入至少2个字符的采购单、SKU、品名或供应商")
    limit = max(1, min(int(limit), 50))
    like = "%" + query.replace("=", "==").replace("%", "=%").replace("_", "=_") + "%"
    rows = _rows(f"""
        SELECT {_ITEM_COLS}, i.plan_sn, COALESCE(i.wid, o.wid) AS wid
          FROM {TABLE_ITEMS} i
          JOIN {TABLE_ORDERS} o ON o.order_sn = i.order_sn
         WHERE i.is_deleted = 0
           AND (i.order_sn = :q OR i.sku = :q
                OR i.product_name LIKE :like ESCAPE '='
                OR o.supplier_name LIKE :like ESCAPE '=')
         ORDER BY i.order_sn DESC, i.item_id
         LIMIT :cap
    """, {"q": query, "like": like, "cap": limit + 1})
    
    for row in rows:
        row["quantity_expected"] = row["quantity_real"]
    return {"records": rows[:limit], "has_more": len(rows) > limit}


def fetch_selected_purchase_items(identities) -> List[Dict[str, Any]]:
    """按复合身份重查被选货品；不信任客户端提供的 SKU 或供应商。"""
    if not identities:
        return []
    params, clauses = {}, []
    for index, (order_sn, item_id) in enumerate(identities):
        params[f"sn_{index}"] = order_sn
        params[f"id_{index}"] = item_id
        clauses.append(f"(i.order_sn = :sn_{index} AND i.item_id = :id_{index})")
    rows = _rows(f"""
        SELECT {_ITEM_COLS}, i.plan_sn, COALESCE(i.wid, o.wid) AS wid
          FROM {TABLE_ITEMS} i
          JOIN {TABLE_ORDERS} o ON o.order_sn = i.order_sn
         WHERE i.is_deleted = 0 AND ({' OR '.join(clauses)})
         ORDER BY i.order_sn, i.item_id
    """, params)
    for row in rows:
        row["quantity_expected"] = row["quantity_real"]
    return rows
