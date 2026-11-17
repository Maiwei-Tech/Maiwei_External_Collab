"""看板底部那张明细表的真数据 —— 「现在有哪些活在手上」。

原来这张表吃的是页面里硬编码的模拟数组(`skuRows` / `arrivalBatches`)。

## 一行 = 一个质检单元

单元(`warehouse_qc_units`)是**贯穿质检 → 组装 → 入库**的那个对象:面单条码编的是它、
上板挂的是它、入库扫的也是它。所以「现在有哪些活」问的就是「有哪些单元没走完」。

## 🔴 状态是**推出来的**,不是某一列

单元自己的 `status` 只到「质检完成」为止,后面的进度分散在别处:

    待质检 / 质检完成   units.status
    组装中 / 待入库      看它挂的那块板的状态(warehouse_boards.status)
    已入库              看有没有入库记录

所以这里按「最靠后的事实」倒推:有入库记录 → 已入库;否则看板;再否则看单元自身。
**不要在这里写回任何状态列** —— 那是各模块自己的域。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

MAX_ROWS = 300


def work_rows(db: Session, status: Optional[str] = None,
              limit: int = MAX_ROWS) -> Dict[str, Any]:
    """在手上的活。默认列出所有没走完的单元,`status` 可筛一种。"""
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    from purchase_warehouse.qc.models import WarehouseBoard, WarehouseQcUnit

    limit = max(1, min(int(limit or MAX_ROWS), MAX_ROWS))

    units = (
        db.query(WarehouseQcUnit)
        .order_by(WarehouseQcUnit.id.desc())
        .limit(limit * 2)          
        .all()
    )
    if not units:
        return {"rows": [], "total": 0}

    ids = [u.id for u in units]
    board_nos = [u.board_no for u in units if u.board_no]
    boards = {
        b.board_no: b.status
        for b in db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no.in_(board_nos)).all()
    } if board_nos else {}

    
    inbound = {
        r[0]: (int(r[1] or 0), r[2])
        for r in db.query(
            WarehouseInboundRecord.unit_id,
            func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0),
            func.max(WarehouseInboundRecord.created_at),
        ).filter(WarehouseInboundRecord.unit_id.in_(ids))
        .group_by(WarehouseInboundRecord.unit_id).all()
    }

    rows: List[Dict[str, Any]] = []
    for u in units:
        
        if u.id in inbound:
            st = "已入库"
        elif u.board_no and boards.get(u.board_no) in ("组装中", "组装完成"):
            st = "待入库" if boards[u.board_no] == "组装完成" else "组装中"
        elif u.status == "质检完成":
            st = "待组装"
        else:
            st = u.status or "待质检"

        if status and st != status:
            continue
        rows.append({
            "unit_id": u.id,
            "sku": u.target_sku,
            "product_name": u.target_product_name,
            "kind": u.kind,
            "status": st,
            "board_no": u.board_no,
            "wid": u.wid,
            "grade": u.grade,
            "is_new": bool(u.is_new_product),
            "qc_by": u.submitted_by_name,
            "qc_at": u.qc_at.isoformat() if u.qc_at else None,
            "inbound_qty": inbound.get(u.id, (0, None))[0],
            
            "urgent": bool(u.ptp_urged_at and not u.qc_at),
        })
        if len(rows) >= limit:
            break

    return {"rows": rows, "total": len(rows)}
