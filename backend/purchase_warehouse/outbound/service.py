"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from purchase_warehouse.inbound.models import WarehouseInboundRecord
from purchase_warehouse.inbound.service import (
    InboundError,
    fetch_qc_unit_snapshot,
    product_names_by_unit,
    shelf_names_by_code,
    _who,
)
from purchase_warehouse.inbound.service import (
    resolve_shelf_code as _inbound_resolve_shelf_code,
)
from purchase_warehouse.outbound.models import WarehouseOutboundRecord


class OutboundError(ValueError):
    """**中文的、可以直接甩到现场手机屏上**的业务错误。

    与 `InboundError` 同一口径:router 只放行这一类的原文,裸 `ValueError` 走
    500 固定文案(理由见 inbound/router.py 的 `_guard`)。
    """


def resolve_shelf_code(db: Session, scanned) -> str:
    """See the collaboration README for environment and data scope."""
    try:
        return _inbound_resolve_shelf_code(db, scanned)
    except InboundError as exc:
        raise OutboundError(str(exc)) from exc






def _qty_by_shelf(db: Session, unit_id: int) -> tuple:
    """(入库量按货架, 出库量按货架) —— 两个 {shelf_code: qty} 字典。

    货架为空的历史行(早期数据 / 手输没解析出来)归到 `""` 这一档,一样要算进去,
    否则它们的货会凭空消失在余量之外。
    """
    ins: Dict[str, int] = {}
    for code, qty in (
        db.query(
            WarehouseInboundRecord.shelf_code,
            func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0),
        )
        .filter(WarehouseInboundRecord.unit_id == unit_id)
        .group_by(WarehouseInboundRecord.shelf_code)
        .all()
    ):
        ins[code or ""] = ins.get(code or "", 0) + int(qty or 0)

    outs: Dict[str, int] = {}
    for code, qty in (
        db.query(
            WarehouseOutboundRecord.shelf_code,
            func.coalesce(func.sum(WarehouseOutboundRecord.quantity), 0),
        )
        .filter(WarehouseOutboundRecord.unit_id == unit_id)
        .group_by(WarehouseOutboundRecord.shelf_code)
        .all()
    ):
        outs[code or ""] = outs.get(code or "", 0) + int(qty or 0)

    return ins, outs


def unit_stock(db: Session, unit_id) -> Dict[str, Any]:
    """扫完面单给现场看的那一屏:这个单元入了多少、出了多少、**每个架子还剩多少**。

    🔴 单元查不到时**不抛错**(同入库的 fail-soft):047 那边偶尔查不到,
       但库存是本模块自己的两张表算出来的,照样给得出数 —— 拦住等于让现场干瞪眼。
    """
    try:
        uid = int(unit_id or 0)
    except (TypeError, ValueError):
        raise OutboundError("面单号不合法")
    if uid <= 0:
        raise OutboundError("面单号不合法")

    snap = fetch_qc_unit_snapshot(db, uid)
    ins, outs = _qty_by_shelf(db, uid)

    if not ins:
        
        raise OutboundError("这件货还没入库,没有可出的库存")

    codes = sorted(set(ins) | set(outs))
    names = shelf_names_by_code(db, [c for c in codes if c])
    shelves = []
    for c in codes:
        got, gone = ins.get(c, 0), outs.get(c, 0)
        shelves.append({
            "shelf_code": c or None,
            "shelf_name": names.get(c),
            "inbound_qty": got,
            "outbound_qty": gone,
            "available_qty": max(0, got - gone),
        })
    
    shelves.sort(key=lambda s: (-s["available_qty"], s["shelf_code"] or ""))

    total_in = sum(ins.values())
    total_out = sum(outs.values())
    return {
        "unit_id": uid,
        "sku": snap.get("sku"),
        "product_name": snap.get("product_name"),
        "kind": snap.get("kind") or "single",
        "board_no": snap.get("board_no"),
        "inbound_qty": total_in,
        "outbound_qty": total_out,
        "available_qty": max(0, total_in - total_out),
        "shelves": shelves,
    }


def stock_by_sku(db: Session, keyword: Optional[str], limit: int = 200) -> List[Dict[str, Any]]:
    """库位查询:按 SKU **模糊**找,这个货现在放在哪些架子上、各剩多少。

    🔴 余量按 **(单元, 货架)** 算完再按 (SKU, 货架) 汇总,**不是直接按 SKU 聚合两张表**。
       同一个 SKU 会有多个质检单元(分批到货),而出库行上的 `sku` 是**快照** ——
       单元改过 target_sku 的话,直接按 sku 两边聚合就会对不上(入库记在旧名下、
       出库记在新名下,两边各自成账)。走单元这一层就不会。

    🔴 **只列还有货的**(available > 0)。出空的架子留在这里只会让人跑一趟空 ——
       历史去出库记录里看,那是另一个问题。
    """
    kw = (keyword or "").strip()
    if not kw:
        raise OutboundError("请输入 SKU")

    
    
    
    
    
    
    
    
    
    
    
    
    detail = (
        db.query(
            WarehouseInboundRecord.unit_id,
            WarehouseInboundRecord.sku,
            WarehouseInboundRecord.shelf_code,
            WarehouseInboundRecord.board_no,
            WarehouseInboundRecord.good_num,
        )
        .filter(WarehouseInboundRecord.sku.ilike(f"%{kw}%"))
        .all()
    )
    if not detail:
        return []

    
    
    ins: Dict[tuple, Dict[str, Any]] = {}
    for uid, sku, code, board_no, qty in detail:
        cell = ins.setdefault((uid, code or ""), {
            "qty": 0, "skus": set(), "board_nos": set(),
        })
        cell["qty"] += int(qty or 0)
        if sku:
            cell["skus"].add(sku)
        if board_no:
            cell["board_nos"].add(board_no)

    
    unit_ids = {uid for uid, _ in ins if uid is not None}
    outs: Dict[tuple, int] = {}
    if unit_ids:
        for uid, code, qty in (
            db.query(
                WarehouseOutboundRecord.unit_id,
                WarehouseOutboundRecord.shelf_code,
                func.coalesce(func.sum(WarehouseOutboundRecord.quantity), 0),
            )
            .filter(WarehouseOutboundRecord.unit_id.in_(unit_ids))
            .group_by(WarehouseOutboundRecord.unit_id, WarehouseOutboundRecord.shelf_code)
            .all()
        ):
            outs[(uid, code or "")] = int(qty or 0)

    
    
    agg: Dict[tuple, Dict[str, Any]] = {}
    for (uid, code), cell in ins.items():
        left = cell["qty"] - outs.get((uid, code), 0)
        if left <= 0:
            continue
        
        
        sku = min(cell["skus"]) if cell["skus"] else None
        key = (sku or "", code)
        row = agg.setdefault(key, {
            "sku": sku, "shelf_code": code or None, "shelf_name": None,
            "quantity": 0, "units": 0, "board_nos": set(),
        })
        row["quantity"] += left
        row["units"] += 1
        row["board_nos"] |= cell["board_nos"]

    if not agg:
        return []

    names = shelf_names_by_code(db, [k[1] for k in agg if k[1]])
    out: List[Dict[str, Any]] = []
    for (sku, code), cell in agg.items():
        cell["shelf_name"] = names.get(code)
        
        cell["board_nos"] = sorted(cell["board_nos"])
        out.append(cell)

    
    out.sort(key=lambda x: (x["sku"] or "", -x["quantity"]))
    return out[:max(1, min(int(limit or 200), 500))]






def submit_outbound(db: Session, unit_id, shelf_code, quantity, user) -> Dict[str, Any]:
    """一次出库提交 = 从一个货架上拿走一个数量,落一行。**不报领星。**

    同一个 SKU 从两个架子各拿一些就调两次,两笔独立的记录 —— 与入库放两个架子
    要提交两次是同一个道理(一条记录 = 一个货架 = 一个数量)。
    """
    try:
        uid = int(unit_id or 0)
        qty = int(quantity or 0)
    except (TypeError, ValueError):
        raise OutboundError("数量必须是整数")
    if uid <= 0:
        
        raise OutboundError("面单号不合法")
    if qty <= 0:
        raise OutboundError("出库数量要大于 0")

    
    
    code = resolve_shelf_code(db, shelf_code)

    
    
    
    
    
    
    
    
    
    
    db.query(WarehouseInboundRecord.id).filter(
        WarehouseInboundRecord.unit_id == uid
    ).with_for_update().all()

    
    ins, outs = _qty_by_shelf(db, uid)
    if not ins:
        raise OutboundError("这件货还没入库,没有可出的库存")
    avail = ins.get(code, 0) - outs.get(code, 0)
    if avail <= 0:
        name = shelf_names_by_code(db, [code]).get(code) or code
        raise OutboundError(f"货架「{name}」上这件货已经出完了")
    if qty > avail:
        name = shelf_names_by_code(db, [code]).get(code) or code
        raise OutboundError(f"超出库存:货架「{name}」上这件货只剩 {avail} 件")

    
    snap = fetch_qc_unit_snapshot(db, uid)
    order_sns = snap.get("order_sns") or []
    operator_id, operator_name = _who(user)

    rec = WarehouseOutboundRecord(
        unit_id=uid,
        sku=snap.get("sku"),
        
        order_sn=order_sns[0] if len(order_sns) == 1 else None,
        board_no=snap.get("board_no"),
        shelf_code=code,
        quantity=qty,
        operator_id=operator_id,
        operator_name=operator_name,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)

    return _record_row(
        rec,
        shelf_name=shelf_names_by_code(db, [code]).get(code),
        product_name=snap.get("product_name"),
        kind=snap.get("kind") or "single",
    )






def _kinds_by_unit(db: Session, unit_ids) -> Dict[Any, str]:
    """{unit_id: 'single'|'combo'} —— **反查、不落库**(同 product_name / shelf_name)。

    出库表刻意没建 `kind` 列:它是质检单元的属性,不是这一笔出库的事实。
    查不到的单元不在返回里,调用方拿到 None,前端按「不是组合品」显示。
    """
    ids = [i for i in set(unit_ids or []) if i]
    if not ids:
        return {}
    from purchase_warehouse.qc.models import WarehouseQcUnit

    try:
        rows = (
            db.query(WarehouseQcUnit.id, WarehouseQcUnit.kind)
            .filter(WarehouseQcUnit.id.in_(ids)).all()
        )
    except Exception:  # noqa: BLE001
        
        db.rollback()
        return {}
    return {r[0]: r[1] for r in rows if r[1]}


def _record_row(rec: WarehouseOutboundRecord, shelf_name: Optional[str] = None,
                product_name: Optional[str] = None,
                kind: Optional[str] = None) -> Dict[str, Any]:
    """一行出参。`shelf_name` / `product_name` / `kind` 都是**反查出来的,不落库** ——
    改了别名或品名之后,历史记录自动显示新的。"""
    return {
        "id": rec.id,
        "unit_id": rec.unit_id,
        "sku": rec.sku,
        "product_name": product_name,
        "kind": kind,
        "order_sn": rec.order_sn,
        "board_no": rec.board_no,
        "shelf_code": rec.shelf_code,
        "shelf_name": shelf_name,
        "quantity": int(rec.quantity or 0),
        "operator_name": rec.operator_name,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


def list_records(
    db: Session,
    sku: Optional[str] = None,
    keyword: Optional[str] = None,
    operator: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    offset: int = 0,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """出库记录列表,最新的在前。

    `sku` 是**精确**匹配(现场扫出来的整串);后台页人手输的半截 SKU / 采购单号走
    `keyword`(两列模糊或)—— 与入库列表同一套口径,别把 `sku` 改成模糊。
    """
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))

    q = db.query(WarehouseOutboundRecord)
    if date_from is not None:
        q = q.filter(WarehouseOutboundRecord.created_at >= date_from)
    if date_to is not None:
        
        q = q.filter(WarehouseOutboundRecord.created_at < date_to)
    if sku:
        q = q.filter(WarehouseOutboundRecord.sku == sku.strip())
    if keyword:
        kw = f"%{keyword.strip()}%"
        q = q.filter(
            WarehouseOutboundRecord.sku.ilike(kw)
            | WarehouseOutboundRecord.order_sn.ilike(kw)
        )
    if operator:
        q = q.filter(WarehouseOutboundRecord.operator_name.ilike(f"%{operator.strip()}%"))

    rows = (
        q.order_by(WarehouseOutboundRecord.id.desc())
        .offset(offset).limit(limit).all()
    )
    if not rows:
        return []

    
    names = shelf_names_by_code(db, [r.shelf_code for r in rows if r.shelf_code])
    products = product_names_by_unit(db, [r.unit_id for r in rows if r.unit_id])
    
    
    
    kinds = _kinds_by_unit(db, [r.unit_id for r in rows if r.unit_id])
    return [
        _record_row(r,
                    shelf_name=names.get(r.shelf_code or ""),
                    product_name=products.get(r.unit_id),
                    kind=kinds.get(r.unit_id))
        for r in rows
    ]
