"""看板那四张图的真数据。

原来四张图吃的都是页面里硬编码的模拟数组。这里换成真的:

    节点分布      各节点当前堆了多少(与顶部七个数同源,不另算一遍)
    各仓待处理    按目的仓分组的待质检 / 待入库
    近 7 日入库   按天的入库件数
    供应商异常    异常台按供应商排行

## 🔴 每张图单独降级

四张图分属不同表、其中一张还跨库。一张查挂了只让那张图空着并给出原因,
别的照常画 —— 一张图的问题让整页空白是不能接受的。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from sqlalchemy import func
from sqlalchemy.orm import Session


def _fail(key: str, name: str, err: Exception) -> Dict[str, Any]:
    return {"key": key, "name": name, "items": [], "error": str(err)}


def charts(db: Session) -> Dict[str, Any]:
    out: List[Dict[str, Any]] = []

    
    
    
    try:
        from . import overview as ov

        keep = {"pending-qc": "待质检", "assembly": "组装中",
                "pending-stock-in": "待入库", "exception": "异常"}
        items = [
            {"name": keep[c["key"]], "value": c["value"]}
            for c in ov.overview(db)["cells"]
            if c["key"] in keep and c.get("value") is not None
        ]
        out.append({"key": "nodes", "name": "节点分布", "items": items})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_fail("nodes", "节点分布", exc))

    
    try:
        from purchase_warehouse.qc.models import WarehouseQcUnit

        rows = (
            db.query(WarehouseQcUnit.wid, func.count(WarehouseQcUnit.id))
            .filter(WarehouseQcUnit.status == "待质检",
                    WarehouseQcUnit.wid.isnot(None))
            .group_by(WarehouseQcUnit.wid).all()
        )
        
        
        names = _warehouse_names([w for w, _ in rows])
        items = [{"name": names.get(w, f"仓 {w}"), "value": int(n)}
                 for w, n in rows]
        items.sort(key=lambda x: -x["value"])
        out.append({"key": "warehouses", "name": "各仓待质检", "items": items})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_fail("warehouses", "各仓待质检", exc))

    
    try:
        from purchase_warehouse.inbound.models import WarehouseInboundRecord

        today = date.today()
        start = datetime.combine(today - timedelta(days=6), datetime.min.time())
        rows = (
            db.query(func.date(WarehouseInboundRecord.created_at),
                     func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0))
            .filter(WarehouseInboundRecord.created_at >= start)
            .group_by(func.date(WarehouseInboundRecord.created_at)).all()
        )
        got = {str(d): int(q or 0) for d, q in rows}
        
        
        items = []
        for i in range(7):
            d = today - timedelta(days=6 - i)
            items.append({"name": f"{d:%m-%d}", "value": got.get(str(d), 0)})
        out.append({"key": "stock_in", "name": "近 7 日入库", "items": items})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_fail("stock_in", "近 7 日入库", exc))

    
    try:
        from purchase_warehouse.exception_center.models import WarehouseException

        
        
        rows = (
            db.query(WarehouseException.order_sn,
                     func.count(WarehouseException.id))
            .filter(WarehouseException.status != "已关闭",
                    WarehouseException.order_sn.isnot(None))
            .group_by(WarehouseException.order_sn).all()
        )
        by_supplier: Dict[str, int] = {}
        sup = _suppliers_of([po for po, _ in rows])
        for po, n in rows:
            
            
            key = sup.get(po) or "未知供应商"
            by_supplier[key] = by_supplier.get(key, 0) + int(n)
        items = sorted(({"name": k, "value": v} for k, v in by_supplier.items()),
                       key=lambda x: -x["value"])[:10]
        out.append({"key": "suppliers", "name": "供应商异常", "items": items})
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out.append(_fail("suppliers", "供应商异常", exc))

    return {"charts": out}


def _warehouse_names(wids: List[int]) -> Dict[int, str]:
    """wid → 仓库名(业务库)。**查不到就返回空字典**,调用方回落显示 wid ——
    图上认不出哪个仓,总比为了一个标签让整张图挂掉强。"""
    if not wids:
        return {}
    try:
        from sqlalchemy import create_engine, text

        from db_url import build_board_db_url

        eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
        with eng.connect() as c:
            rows = c.execute(text(
                "SELECT DISTINCT wid, ware_house_name FROM erp_purchase_orders "
                " WHERE wid IN :ids AND ware_house_name <> ''"
            ).bindparams(ids=tuple(wids) if len(wids) > 1 else (wids[0], wids[0]))
            ).fetchall()
        return {int(w): n for w, n in rows if w is not None}
    except Exception:  # noqa: BLE001
        return {}


def _suppliers_of(order_sns: List[str]) -> Dict[str, str]:
    """采购单号 → 供应商名(业务库)。查不到就返回空,调用方归到「未知供应商」。"""
    sns = [x for x in set(order_sns or []) if x]
    if not sns:
        return {}
    try:
        from sqlalchemy import create_engine, text

        from db_url import build_board_db_url

        eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
        with eng.connect() as c:
            rows = c.execute(text(
                "SELECT order_sn, supplier_name FROM erp_purchase_orders "
                " WHERE order_sn IN :sns AND supplier_name <> ''"
            ).bindparams(sns=tuple(sns) if len(sns) > 1 else (sns[0], sns[0]))
            ).fetchall()
        return {a: b for a, b in rows}
    except Exception:  # noqa: BLE001
        return {}
