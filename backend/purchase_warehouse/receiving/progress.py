"""采购单的已登记实物箱数；与商品数量、本次质检范围分开。"""
from sqlalchemy import Text, cast, or_

from .models import WarehousePackage


def _order_sns(orders):
    """只认当前顶层摘要，不把人工改挂历史当成当前采购归属。"""
    if not isinstance(orders, list):
        return []
    return list(dict.fromkeys(
        row["order_sn"].strip() for row in orders
        if isinstance(row, dict) and isinstance(row.get("order_sn"), str)
        and row["order_sn"].strip()
    ))


def package_order_progress(db, packages):
    """一次批量读取相关箱，按当前精确 PO 成员及独立 ID 累计。

    packages 只决定要展示哪些 PO；统计不继承列表日期、页码等筛选。
    历史歧义记录仍各自保留，不猜测箱身份或总箱数。
    """
    package_sns = {p.id: _order_sns(p.matched_orders_json) for p in packages}
    wanted = {sn for sns in package_sns.values() for sn in sns}
    boxes = {sn: set() for sn in wanted}
    if wanted:
        
        
        rows = (db.query(WarehousePackage.id, WarehousePackage.matched_orders_json)
                .filter(or_(*[cast(WarehousePackage.matched_orders_json, Text)
                              .contains(sn, autoescape=True) for sn in sorted(wanted)]))
                .all())
        for package_id, orders in rows:
            for sn in _order_sns(orders):
                if sn in boxes:
                    boxes[sn].add(package_id)
    return {
        package_id: [{"order_sn": sn, "received_boxes": len(boxes[sn]),
                      "total_boxes": None, "total_known": False} for sn in sns]
        for package_id, sns in package_sns.items()
    }


def package_goods_progress(db, packages):
    """采购商品数量与箱数分列；本页筛选不截断整张PO累计。"""
    from purchase_warehouse.qc.quantity_batches import goods_progress

    package_sns = {p.id: _order_sns(p.matched_orders_json) for p in packages}
    progress = goods_progress(db, {sn for sns in package_sns.values() for sn in sns})
    return {pid: [row for row in progress if row["order_sn"] in sns]
            for pid, sns in package_sns.items()}


def goods_progress_text(rows):
    """导出沿用列表同一事实；空数不写成0。"""
    def amount(value):
        return "数量未记录" if value is None else str(value)

    return "\n".join(
        f'{r["order_sn"]} · {r.get("sku") or r.get("product_name") or "采购商品"} · '
        f'{"采购参考" if r["purchase_quantity_source"] == "snapshot" else "采购"} '
        f'{amount(r["purchase_quantity"])} · 实收 {amount(r["received_quantity"])} · '
        f'已记录质检 {amount(r["checked_quantity"])} · 未到 {amount(r["not_arrived_quantity"])} '
        f'({r.get("unit_label") or "采购单位"})' for r in rows)
