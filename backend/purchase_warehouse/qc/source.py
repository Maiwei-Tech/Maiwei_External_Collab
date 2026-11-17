"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text

from purchase_warehouse.source import is_scannable_logistics

__all__ = [
    "fetch_items_by_logistics",
    "fetch_items_by_order_sn",
    "fetch_sibling_logistics",
    "fetch_store_by_order_sku",
]










_SELECT_COLS = """
    i.order_sn        AS order_sn,
    i.item_id         AS item_id,
    i.sku             AS sku,
    i.product_name    AS product_name,
    o.supplier_name   AS supplier_name,
    -- 入库(049)报领星建采购入库单时 `supplier_id` / `sys_supplier_id` **二选一必填**。
    -- 实测 erp_purchase_orders.supplier_id 27196/27196 全非空,按 order_sn join 到
    -- 有 plan_sn 的采购子项覆盖率 36483/36483 = 100%。
    -- ⚠️ 只在**表头**上,子项表没有这一列 —— 不要照 wid 的样子写 i.supplier_id。
    o.supplier_id     AS supplier_id,
    i.quantity_real   AS quantity_expected,
    i.quantity_receive AS quantity_receive_erp,
    i.plan_sn         AS plan_sn,
    -- 入库(049)要拿 wid 去调领星确认收货。实测子项级填充率 100%(近 5000 行 0 空),
    -- 且与表头 o.wid **完全一致**(36491 行全同、表头无空),所以直接取子项级,
    -- 不用像 caigoudan 那样写 COALESCE(item_wid, wid)。全库只有 10 个仓库。
    i.wid             AS wid,
    i.ware_house_name AS warehouse_name
"""


def _engine():
    
    
    from erp_purchase_orders.db import get_engine

    return get_engine()


def _rows(sql: str, params: Dict[str, Any],
          expanding: tuple = ()) -> List[Dict[str, Any]]:
    """`expanding` 里的参数名会被绑成 IN 列表(SQLAlchemy 的 expanding bindparam)。"""
    stmt = text(sql)
    for name in expanding:
        stmt = stmt.bindparams(bindparam(name, expanding=True))
    with _engine().connect() as conn:
        return [dict(r) for r in conn.execute(stmt, params).mappings()]


def fetch_quantity_targets(order_sns):
    """整单当前采购商品目标；不联物流表、不使用ERP收货量。"""
    from datetime import datetime

    wanted = sorted(set(order_sns))
    if not wanted:
        return {}
    rows = _rows("SELECT order_sn, item_id, sku, product_name, quantity_real, is_deleted "
                 "FROM erp_purchase_order_items WHERE order_sn IN :orders",
                 {"orders": wanted}, expanding=("orders",))
    at = datetime.now().isoformat()
    return {(r["order_sn"], r["item_id"]): {
        "quantity": None if r["is_deleted"] or r["quantity_real"] is None else int(r["quantity_real"]),
        "sku": r["sku"], "product_name": r["product_name"], "lookup_at": at,
    } for r in rows}


def fetch_items_by_logistics(no: Optional[str]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not is_scannable_logistics(no):
        return []
    
    
    
    
    return _rows(
        f"""
        SELECT {_SELECT_COLS}
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders      o ON o.order_sn = i.order_sn
        WHERE i.is_deleted = 0
          AND EXISTS (SELECT 1
                        FROM erp_purchase_order_logistics l
                       WHERE l.order_sn = i.order_sn
                         AND l.logistics_order_no = :no
                         AND l.is_deleted = 0)
        ORDER BY i.order_sn, i.item_id
        """,
        {"no": (no or "").strip()},
    )


def fetch_items_by_order_sn(order_sn: Optional[str]) -> List[Dict[str, Any]]:
    """按 PO 单号拿 SKU 明细 —— 补发件 / 无物流号的件 / 手动搜 PO 兜底(设计 A13)。

    补发是对 PO 单来的(登记时填了 PO);无物流号的件在收货登记时也已经有 PO。
    """
    sn = (order_sn or "").strip()
    if not sn:
        return []
    return _rows(
        f"""
        SELECT {_SELECT_COLS}
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders      o ON o.order_sn = i.order_sn
        WHERE i.order_sn = :sn AND i.is_deleted = 0
        ORDER BY i.item_id
        """,
        {"sn": sn},
    )


def fetch_store_by_order_sku(order_sn: Optional[str], sku: Optional[str]) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sn = (order_sn or "").strip()
    s = (sku or "").strip()
    if not sn or not s:
        return None
    rows = _rows(
        """
        SELECT i.sid AS sid, i.fnsku AS fnsku
        FROM erp_purchase_order_items i
        WHERE i.order_sn = :sn AND i.sku = :sku AND i.is_deleted = 0
        ORDER BY i.item_id
        LIMIT 1
        """,
        {"sn": sn, "sku": s},
    )
    if not rows:
        return None
    raw = rows[0]
    try:
        sid = int(str(raw.get("sid") or "0").strip() or 0)
    except ValueError:
        sid = 0
    return {"sid": sid, "fnsku": str(raw.get("fnsku") or "").strip()}


def fetch_suppliers_by_order_sns(sns) -> Dict[str, int]:
    """See the collaboration README for environment and data scope."""
    uniq = [str(x).strip() for x in (sns or []) if str(x or "").strip()]
    uniq = list(dict.fromkeys(uniq))[:200]
    if not uniq:
        return {}
    rows = _rows(
        """
        SELECT o.order_sn AS sn, o.supplier_id AS sid
        FROM erp_purchase_orders o
        WHERE o.order_sn IN :sns AND o.supplier_id IS NOT NULL
        """,
        {"sns": uniq},
        expanding=("sns",),
    )
    out: Dict[str, int] = {}
    for r in rows:
        try:
            out[str(r["sn"]).strip()] = int(r["sid"])
        except (TypeError, ValueError):
            continue
    return out


def fetch_recent_orders_by_sku(sku: Optional[str], limit: int = 20) -> List[str]:
    """一个 SKU → 最近几张含它的 PO 单号。追溯台按 SKU 查的**兜底**。

    为什么需要:本库的 `warehouse_qc_items` 要**质检扫过单**才有行,所以一个
    刚收货、还没进质检台的 SKU 在本库里查无此物。而 ERP 的采购单明细一直都有 ——
    顺着 SKU → PO → 快递单 → 包裹,照样找得到那票货。

    ⚠️ 只在本库直查落空时才调(常见 SKU 可能对几十张 PO,这一步不便宜)。
    """
    s = (sku or "").strip()
    if not s:
        return []
    rows = _rows(
        """
        SELECT DISTINCT i.order_sn AS sn
        FROM erp_purchase_order_items i
        WHERE i.sku = :sku AND i.is_deleted = 0
          AND i.order_sn IS NOT NULL AND i.order_sn <> ''
        ORDER BY i.order_sn DESC
        LIMIT :lim
        """,
        {"sku": s, "lim": max(1, min(int(limit or 20), 50))},
    )
    return [r["sn"] for r in rows if r.get("sn")]


def fetch_logistics_for_sku(sku: str, logistics_nos) -> List[str]:
    """现场显式查询：只在当前未快照箱的物流号内，精确查采购 SKU。

    物流表没有箱内 SKU，结果表示该箱关联 PO 含该 SKU。以现场候选箱约束查询，
    不按采购时间截断，不影响追溯页原有的输入即查兜底。
    """
    s = (sku or "").strip()
    nos = list(dict.fromkeys(str(no).strip() for no in logistics_nos
                             if is_scannable_logistics(no)))
    if not s or not nos:
        return []
    rows = _rows(
        """
        SELECT DISTINCT l.logistics_order_no AS no
        FROM erp_purchase_order_logistics l
        WHERE l.logistics_order_no IN :nos AND l.is_deleted = 0
          AND EXISTS (SELECT 1 FROM erp_purchase_order_items i
                      WHERE i.order_sn = l.order_sn AND i.sku = :sku
                        AND i.is_deleted = 0)
        """,
        {"sku": s, "nos": nos}, expanding=("nos",),
    )
    return [r["no"] for r in rows if r.get("no")]


def fetch_logistics_by_order_sns(sns) -> List[str]:
    """一批 PO → 它们的全部快递单号(去重)。与上面那条配套用。"""
    uniq = [str(x).strip() for x in (sns or []) if str(x or "").strip()]
    uniq = list(dict.fromkeys(uniq))[:100]
    if not uniq:
        return []
    rows = _rows(
        """
        SELECT DISTINCT l.logistics_order_no AS no
        FROM erp_purchase_order_logistics l
        WHERE l.order_sn IN :sns
          AND l.is_deleted = 0
          AND l.logistics_order_no IS NOT NULL AND l.logistics_order_no <> ''
        """,
        {"sns": uniq},
        expanding=("sns",),
    )
    return [r["no"] for r in rows if r.get("no")]


def fetch_orders_by_logistics_nos(nos) -> Dict[str, List[str]]:
    """See the collaboration README for environment and data scope."""
    uniq = [str(x).strip() for x in (nos or []) if str(x or "").strip()]
    uniq = list(dict.fromkeys(uniq))[:500]
    if not uniq:
        return {}
    rows = _rows(
        """
        SELECT l.logistics_order_no AS no, l.order_sn AS sn
        FROM erp_purchase_order_logistics l
        WHERE l.logistics_order_no IN :nos
          AND l.is_deleted = 0
          AND l.order_sn IS NOT NULL AND l.order_sn <> ''
        """,
        {"nos": uniq},
        expanding=("nos",),
    )
    out: Dict[str, List[str]] = {}
    for r in rows:
        out.setdefault(r["no"], [])
        if r["sn"] not in out[r["no"]]:
            out[r["no"]].append(r["sn"])
    return out


def fetch_sibling_logistics(order_sn: Optional[str]) -> List[Dict[str, Any]]:
    """同一 PO 下的全部快递单号 —— 提示 1 的数据源(设计 §3.1.1)。

    用途:提示质检员「这单还有别的包裹」,好让同一 PO 尽量由一个人做完。
    只回快递单号与快递公司,暂存位/收货状态由调用方回本库查。
    """
    sn = (order_sn or "").strip()
    if not sn:
        return []
    return _rows(
        """
        SELECT DISTINCT l.logistics_order_no AS logistics_no,
                        l.logistics_company  AS logistics_company
        FROM erp_purchase_order_logistics l
        WHERE l.order_sn = :sn
          AND l.is_deleted = 0
          AND l.logistics_order_no IS NOT NULL
          AND l.logistics_order_no <> ''
        ORDER BY l.logistics_order_no
        """,
        {"sn": sn},
    )
