"""看板顶部那七个数 —— 「现在各节点堆了多少活」。

原来这七个数是**页面里硬编码的模拟数组**(dashboard.vue 内置,刷新提示原文就是
「已刷新模拟 BI 数据」)。这里把它们换成真的。

## 口径:问的是「此刻堆着多少」,不是「今天做了多少」

除了「今日入库」是当日累计,其余六个都是**当前存量** —— 看板顶部要回答的是
「现在哪一步最堵」,那是个瞬时快照,跟日期无关。

## 🔴 跨了两个库,而且每一格都要能单独降级

    待到货            业务库 erp_purchase_orders(status=2 待到货)
    加急/待质检/异常   PG:质检单元、异常台
    组装中/待入库      PG:周转板状态
    今日入库          PG:入库记录

任何一格查挂了只让那一格显示「取不到」,别的照常 —— 七个数分属四张表两个库,
一个出问题就整页空白是不能接受的。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from sqlalchemy import func
from sqlalchemy.orm import Session


def _cell(key: str, label: str, value, caption: str, tone: str = "brand",
          unit: str = "") -> Dict[str, Any]:
    return {"key": key, "label": label, "value": value, "caption": caption,
            "tone": tone, "unit": unit}


def _broken(key: str, label: str, caption: str, err: Exception) -> Dict[str, Any]:
    """🔴 查挂了 `value` 给 **None 不给 0** —— 0 会被读成「这一步没积压」,
    而那是完全相反的结论。"""
    return {"key": key, "label": label, "value": None, "caption": caption,
            "tone": "default", "unit": "", "error": str(err)}


def overview(db: Session) -> Dict[str, Any]:
    """七个数,一格一格来,各自 try —— 见模块注释。"""
    cells: List[Dict[str, Any]] = []

    
    try:
        from sqlalchemy import create_engine, text

        from db_url import build_board_db_url

        eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
        with eng.connect() as c:
            n = c.execute(text(
                "SELECT COUNT(*) FROM erp_purchase_orders WHERE status = 2"
            )).scalar()
        cells.append(_cell("pending-arrival", "待到货", int(n or 0),
                           "采购单已下未到"))
    except Exception as exc:  # noqa: BLE001
        cells.append(_broken("pending-arrival", "待到货", "采购单已下未到", exc))

    
    try:
        from purchase_warehouse.qc.models import WarehouseQcUnit

        pending_qc = (
            db.query(func.count(WarehouseQcUnit.id))
            .filter(WarehouseQcUnit.status == "待质检").scalar()
        )
        cells.append(_cell("pending-qc", "待质检", int(pending_qc or 0),
                           "已到货未质检"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        cells.append(_broken("pending-qc", "待质检", "已到货未质检", exc))

    try:
        from purchase_warehouse.qc.models import WarehouseQcUnit

        
        urgent = (
            db.query(func.count(WarehouseQcUnit.id))
            .filter(WarehouseQcUnit.ptp_urged_at.isnot(None),
                    WarehouseQcUnit.qc_at.is_(None),
                    WarehouseQcUnit.status != "已终止").scalar()
        )
        cells.append(_cell("urgent", "加急", int(urgent or 0),
                           "已催办未完成", tone="warning"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        cells.append(_broken("urgent", "加急", "已催办未完成", exc))

    try:
        from purchase_warehouse.exception_center.models import WarehouseException

        
        
        open_exc = (
            db.query(func.count(WarehouseException.id))
            .filter(WarehouseException.status != "已关闭").scalar()
        )
        cells.append(_cell("exception", "异常", int(open_exc or 0),
                           "未关闭的异常", tone="danger"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        cells.append(_broken("exception", "异常", "未关闭的异常", exc))

    
    try:
        from purchase_warehouse.qc.models import WarehouseBoard

        rows = dict(
            db.query(WarehouseBoard.status, func.count(WarehouseBoard.id))
            .group_by(WarehouseBoard.status).all()
        )
        cells.append(_cell("assembly", "组装中", int(rows.get("组装中", 0)),
                           "板在产线上", tone="warning"))
        cells.append(_cell("pending-stock-in", "待入库",
                           int(rows.get("组装完成", 0)),
                           "组装完成未入库", tone="success"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        cells.append(_broken("assembly", "组装中", "板在产线上", exc))
        cells.append(_broken("pending-stock-in", "待入库", "组装完成未入库", exc))

    
    try:
        from purchase_warehouse.inbound.models import WarehouseInboundRecord

        start = datetime.combine(date.today(), datetime.min.time())
        qty = (
            db.query(func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0))
            .filter(WarehouseInboundRecord.created_at >= start,
                    WarehouseInboundRecord.created_at < start + timedelta(days=1))
            .scalar()
        )
        cells.append(_cell("stock-in", "今日入库", int(qty or 0),
                           "入库数量", tone="default", unit="件"))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        cells.append(_broken("stock-in", "今日入库", "入库数量", exc))

    return {"cells": cells}
