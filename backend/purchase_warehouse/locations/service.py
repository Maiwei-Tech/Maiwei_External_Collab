"""位置管理的读聚合与写委托。模块职责与门禁见 `__init__.py`。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session


logger = logging.getLogger(__name__)












def _section(ok: bool, rows: List[Dict[str, Any]], err: str = "") -> Dict[str, Any]:
    return {"ok": ok, "rows": rows, "error": err}


def _staging(db: Session) -> Dict[str, Any]:
    """收货暂存位 + 每个位置上现在压着几个包裹。

    ⚠️ 包裹上的 `staging_location` 是**名字快照**,没有外键、没有索引
    (receiving/models.py 明说是刻意的)。所以「在用数」只能按字符串匹配,
    而且会漏掉名录外的账外值(比如质检工作台补登记时写死的「质检台」)。
    页面上要说清这个数是「按名字数的」,不是外键统计。
    """
    try:
        with db.begin_nested():
            from purchase_warehouse.receiving import service as recv
            from purchase_warehouse.receiving.models import WarehousePackage

            rows = recv.list_staging_locations(db)
            names = [r["name"] for r in rows]
            used: Dict[str, int] = {}
            if names:
                for nm, n in (
                    db.query(WarehousePackage.staging_location,
                             func.count(WarehousePackage.id))
                    .filter(WarehousePackage.staging_location.in_(names))
                    .group_by(WarehousePackage.staging_location)
                    .all()
                ):
                    used[nm] = int(n or 0)
            for r in rows:
                r["in_use"] = used.get(r["name"], 0)
        return _section(True, rows)
    except Exception as exc:                        # noqa: BLE001
        logger.exception("locations.staging.failed: %s", exc)
        return _section(False, [], str(exc))


def _boards(db: Session) -> Dict[str, Any]:
    """质检周转板。**四种状态全要** —— 主管问的是「我一共几块板、在谁手里」。"""
    try:
        with db.begin_nested():
            from purchase_warehouse.qc import service as qc

            return _section(True, qc.list_all_boards(db))
    except Exception as exc:                        # noqa: BLE001
        logger.exception("locations.boards.failed: %s", exc)
        return _section(False, [], str(exc))


def _shelves(db: Session) -> Dict[str, Any]:
    """库存货架 + 每个货架上有几笔入库记录(有货就删不掉,和名录里的删除语义不同)。"""
    try:
        with db.begin_nested():
            from purchase_warehouse.inbound import service as inb

            rows = inb.list_shelves(db)
            for r in rows:
                r["in_use"] = inb._shelf_in_use(db, r["code"])
        return _section(True, rows)
    except Exception as exc:                        # noqa: BLE001
        logger.exception("locations.shelves.failed: %s", exc)
        return _section(False, [], str(exc))


def _lines(db: Session) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    try:
        with db.begin_nested():
            from purchase_warehouse.assembly import service as assy

            rows = assy.list_lines(db)
        return _section(True, rows)
    except Exception as exc:                        # noqa: BLE001
        logger.exception("locations.lines.failed: %s", exc)
        return _section(False, [], str(exc))


def _return_handlers(db: Session) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    try:
        with db.begin_nested():
            from purchase_warehouse.exception_center import service as exc_service

            rows = [{"id": h.id, "user_id": h.user_id, "name": h.name}
                    for h in exc_service.list_return_handlers(db)]
        return _section(True, rows)
    except Exception as exc:                        # noqa: BLE001
        logger.exception("locations.return_handlers.failed: %s", exc)
        return _section(False, [], str(exc))


def overview(db: Session) -> Dict[str, Any]:
    """五种位置一把抓。任何一家挂了,另外几块照常出。"""
    return {
        "staging": _staging(db),
        "boards": _boards(db),
        "shelves": _shelves(db),
        
        
        "lines": _lines(db),
        
        "return_handlers": _return_handlers(db),
    }















def create_staging(db: Session, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.receiving import service as recv

    return recv.create_staging_location(db, name)


def rename_staging(db: Session, location_id: int, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.receiving import service as recv

    return recv.update_staging_location(db, location_id, name)


def delete_staging(db: Session, location_id: int) -> Dict[str, Any]:
    from purchase_warehouse.receiving import service as recv

    return recv.delete_staging_location(db, location_id)


def create_shelf(db: Session, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.inbound import service as inb

    return inb.create_shelf(db, name)


def rename_shelf(db: Session, shelf_id: int, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.inbound import service as inb

    return inb.rename_shelf(db, shelf_id, name)


def delete_shelf(db: Session, shelf_id: int) -> Dict[str, Any]:
    from purchase_warehouse.inbound import service as inb

    return inb.delete_shelf(db, shelf_id)


def create_board(db: Session, board_no: Optional[str]) -> Dict[str, Any]:
    """新开一块周转板。

    ⚠️ 走的是 047 的 `upsert_board` —— 板号已存在就**原样返回**,不报错、
       更不会改它的 status(那会把组装写的「组装中」覆盖回「装载中」)。
       所以这个接口是幂等的:管理员重复点不会出事,但也不要指望它报「已存在」。
    """
    from purchase_warehouse.qc import service as qc

    no = (board_no or "").strip()
    if not no:
        raise ValueError("板号不能为空")
    if len(no) > 64:
        raise ValueError("板号最长 64 个字符")
    board = qc.upsert_board(db, no)
    return {"id": board.id, "board_no": board.board_no, "status": board.status,
            "unit_count": 0}


def board_detail(db: Session, board_id: int) -> Dict[str, Any]:
    """主管查看当前一轮板内明细，复用质检口径；不签发组装凭证或改板状态。"""
    from purchase_warehouse.qc import service as qc
    from purchase_warehouse.qc.models import WarehouseBoard

    board = db.get(WarehouseBoard, board_id)
    if board is None:
        raise ValueError("周转板不存在")
    return qc.get_board(db, board.board_no)


def rename_board(db: Session, board_id: int, board_no: str) -> Dict[str, Any]:
    from purchase_warehouse.qc import service as qc

    return qc.rename_board(db, board_id, board_no)


def delete_board(db: Session, board_id: int) -> Dict[str, Any]:
    from purchase_warehouse.qc import service as qc

    return qc.delete_board(db, board_id)







def create_line(db: Session, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.assembly import service as assy

    return assy.create_line(db, name)


def rename_line(db: Session, line_id: int, name: Optional[str]) -> Dict[str, Any]:
    from purchase_warehouse.assembly import service as assy

    return assy.rename_line(db, line_id, name)


def delete_line(db: Session, line_id: int) -> Dict[str, Any]:
    from purchase_warehouse.assembly import service as assy

    return assy.delete_line(db, line_id)
