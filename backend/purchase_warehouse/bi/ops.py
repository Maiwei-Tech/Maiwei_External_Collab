"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text


_PO_VOID = (-1,)
_PLAN_VOID = (4,)
_PO_DONE = 9
_PLAN_DONE = 3


def _engine():
    from db_url import build_board_db_url

    return create_engine(build_board_db_url(charset=True), pool_pre_ping=True)


def _month_expr(month: Optional[str]) -> tuple:
    """'YYYY-MM' → (SQL 条件, 参数)。不传就是当月。"""
    if month:
        try:
            y, m = month.split("-")
            int(y), int(m)
        except Exception:
            raise ValueError("月份要写成 YYYY-MM")
        return "DATE_FORMAT(:mstart, '%Y-%m-01')", f"{month}-01"
    return "DATE_FORMAT(CURDATE(), '%Y-%m-01')", None


def _card(key: str, name: str, unit: str, should: int, undone: int,
          **extra) -> Dict[str, Any]:
    """一个统计格。`done` 由 should-undone 推出来,不单独查 —— 三个数各查一次
    迟早互相对不上(查询之间数据还在变)。"""
    should, undone = int(should or 0), int(undone or 0)
    return {
        "key": key, "name": name, "unit": unit,
        "should": should, "undone": undone, "done": max(0, should - undone),
        **extra,
    }


def ops_stats(month: Optional[str] = None) -> Dict[str, Any]:
    """三端的应完成 / 未完成。**任何一端查挂了只降级那一段**。"""
    expr, mstart = _month_expr(month)
    p = {"mstart": mstart} if mstart else {}
    eng = _engine()
    out: Dict[str, Any] = {"month": month or "本月", "sections": []}

    with eng.connect() as c:
        def one(sql: str) -> Any:
            return c.execute(text(sql.replace("{M}", expr)), p).fetchone()

        
        try:
            cards: List[Dict[str, Any]] = []

            
            r = one("""
                SELECT COUNT(*),
                       SUM(status <> 9),
                       COALESCE(SUM(quantity_total), 0),
                       COALESCE(SUM(GREATEST(quantity_total - quantity_entry, 0)), 0)
                  FROM erp_purchase_orders
                 WHERE create_time >= {M} AND status <> -1
            """)
            cards.append(_card("po", "采购单", "单", r[0], r[1]))
            cards.append(_card("po_qty", "采购单产品", "件", r[2], r[3]))

            
            r = one("""
                SELECT COUNT(*),
                       SUM(status <> 3),
                       COALESCE(SUM(group_quantity_process_plan), 0),
                       COALESCE(SUM(GREATEST(group_quantity_process_plan
                                             - group_quantity_processed, 0)), 0)
                  FROM process_plan
                 WHERE create_time >= {M} AND status <> 4
            """)
            cards.append(_card("plan", "加工计划", "个", r[0], r[1]))
            cards.append(_card("plan_qty", "加工计划产品", "件", r[2], r[3]))

            out["sections"].append(
                {"key": "inbound", "name": "入库端", "cards": cards})
        except Exception as exc:  # noqa: BLE001
            out["sections"].append(
                {"key": "inbound", "name": "入库端", "cards": [],
                 "error": str(exc)})

        
        try:
            r = one("""
                SELECT COUNT(*), SUM(status = 'PENDING')
                  FROM shipping_process
                 WHERE start_time >= {M} AND status <> 'CANCELED'
            """)
            plans = _card("plan_count", "发货计划", "票", r[0], r[1])

            r = one("""
                SELECT COUNT(*), SUM(sp.status = 'PENDING'),
                       COALESCE(SUM(sd.plan_quantity), 0),
                       COALESCE(SUM(IF(sp.status = 'PENDING',
                                       sd.plan_quantity, 0)), 0)
                  FROM shipping_process sp
                  JOIN sku_details sd ON sd.serial_number = sp.serial_number
                 WHERE sp.start_time >= {M} AND sp.status <> 'CANCELED'
            """)
            skus = _card("sku_lines", "发货 SKU", "行", r[0], r[1])
            qty = _card("qty", "发货产品", "件", r[2], r[3])

            
            nodes = {
                (row[0] or ""): int(row[1] or 0)
                for row in c.execute(text(
                    "SELECT current_node, COUNT(*) FROM shipping_process "
                    f" WHERE start_time >= {expr} AND status = 'PENDING' "
                    " GROUP BY current_node"), p).fetchall()
            }

            def node_card(key, name, node):
                """某个节点上**堆着多少票**。这里的 should 就是「流到这一步的量」,
                所以 should == undone —— 卡在这儿的都还没做完。"""
                n = nodes.get(node, 0)
                return _card(key, name, "票", n, n, node=node)

            out["sections"].append({
                "key": "outbound", "name": "出库端",
                "cards": [plans, skus, qty,
                          node_card("picking", "拣货节点", "仓库配货审批"),
                          node_card("packing", "打包节点", "仓库打包审批")],
            })
            out["sections"].append({
                "key": "logistics", "name": "物流端",
                "cards": [node_card("logi", "物流节点", "仓库物流审批"),
                          node_card("invoice", "发票节点", "提交发票附件")],
            })
        except Exception as exc:  # noqa: BLE001
            for key, name in (("outbound", "出库端"), ("logistics", "物流端")):
                out["sections"].append(
                    {"key": key, "name": name, "cards": [], "error": str(exc)})

    return out
