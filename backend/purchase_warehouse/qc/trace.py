"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from datetime import datetime

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from purchase_warehouse.qc.models import WarehouseQcItem, WarehouseQcUnit
from purchase_warehouse.waybills import confirmed_parent_clause, normalize_waybill, package_lookup_numbers



MAX_PACKAGES = 20


def _like(term: str) -> str:
    """把用户输入包成 LIKE 的 `%term%`,并转义 LIKE 的两个通配符。

    🔴 不转义的话,现场输一个 `_` 或 `%` 会变成通配符 —— `%` 匹配全表,
       而人以为自己在查一个具体的号。SKU 里带下划线是常事。
    """
    t = (term or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{t}%"


def _pkgs_by_logistics(db: Session, no: str, *, fuzzy: bool = False) -> List[Any]:
    from purchase_warehouse.receiving.models import WarehousePackage

    col = WarehousePackage.logistics_no
    parent = WarehousePackage.parent_logistics_no
    confirmed = confirmed_parent_clause(db, WarehousePackage)
    cond = (or_(col.like(_like(no), escape="\\"),
                and_(confirmed, parent.like(_like(no), escape="\\"))) if fuzzy
            else or_(col == no, and_(confirmed, parent == no)))
    return db.query(WarehousePackage).filter(cond).all()


def _board_nos_from_inbound(db: Session, unit_ids) -> List[str]:
    """See the collaboration README for environment and data scope."""
    uids = [int(x) for x in (unit_ids or []) if x]
    if not uids:
        return []
    try:
        with db.begin_nested():
            from purchase_warehouse.inbound.models import WarehouseInboundRecord

            return sorted({
                r[0] for r in
                db.query(WarehouseInboundRecord.board_no)
                .filter(WarehouseInboundRecord.unit_id.in_(uids))
                .distinct().all() if r[0]
            })
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-trace] 读入库板号快照跳过: {exc}")
        return []


def _pkg_ids_by_matched_orders(db: Session, order_sn: str) -> List[int]:
    """PO → 包裹,**不出本库**:收货登记时就把 PO 写进了 `matched_orders_json`。

    比走 ERP 便宜也更准(那是我们自己确认过的匹配结果),所以排在 ERP 兜底之前。
    """
    from . import service as qc_service

    try:
        hit = qc_service.packages_by_order_sns(db, [order_sn])
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] 按 PO 反查包裹(matched_orders_json)失败: {exc}")
        return []
    return sorted({p.id for p in (hit.get(order_sn) or []) if getattr(p, "id", None)})


def _pkg_ids_by_order_via_erp(db: Session, order_sn: str) -> List[int]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    from . import source as qc_source

    try:
        nos = qc_source.fetch_logistics_by_order_sns([order_sn])
        if not nos:
            return []
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] 按 PO 走 ERP 兜底失败(当作查不到): {exc}")
        return []
    try:
        with db.begin_nested():
            from .service import packages_for_logistics_numbers
            return [p.id for p in packages_for_logistics_numbers(db, nos[:500])]
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] 按 PO 兜底反查包裹失败: {exc}")
        return []


def _pkg_ids_by_board_history(db: Session, board_no: str,
                              *, fuzzy: bool = False) -> List[int]:
    """板号 → **入库记录里的不可变快照** → 单元 → 包裹。

    `units.board_no` 会被腾空清掉,而 `warehouse_inbound_records.board_no`
    是入库那一刻的快照、永不改 —— 查历史轮次只能靠它。

    ⚠️ 跨模块读 049 的表,包 SAVEPOINT + fail-soft。
    """
    try:
        with db.begin_nested():
            from purchase_warehouse.inbound.models import WarehouseInboundRecord

            bcol = WarehouseInboundRecord.board_no
            bcond = (bcol.like(_like(board_no), escape="\\") if fuzzy
                     else bcol == board_no)
            uids = [r[0] for r in
                    db.query(WarehouseInboundRecord.unit_id)
                    .filter(bcond).distinct().all() if r[0]]
            if not uids:
                return []
            return sorted({
                r[0] for r in
                db.query(WarehouseQcItem.package_id)
                .filter(WarehouseQcItem.unit_id.in_(uids)).all() if r[0]
            })
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] 按板号查历史轮次失败(当作查不到): {exc}")
        return []


def _pkg_ids_by_sku_via_erp(db: Session, sku: str) -> List[int]:
    """SKU → ERP 采购单明细 → PO → 快递单 → 本库包裹。**只在本库直查落空时用。**

    整段 fail-soft:ERP 在业务库(另一个 engine)、可能不可达 —— 兜底查不成
    就当没查到,不能让整个追溯挂掉。
    """
    from purchase_warehouse.receiving.models import WarehousePackage

    from . import source as qc_source

    try:
        sns = qc_source.fetch_recent_orders_by_sku(sku)
        if not sns:
            return []
        nos = qc_source.fetch_logistics_by_order_sns(sns)
        if not nos:
            return []
    except Exception as exc:                        # noqa: BLE001
        print(f"[pw-qc] 按 SKU 走 ERP 兜底失败(当作查不到): {exc}")
        return []

    try:
        with db.begin_nested():
            from .service import packages_for_logistics_numbers
            return [p.id for p in packages_for_logistics_numbers(db, nos[:500])]
    except Exception as exc:                        # noqa: BLE001
        print(f"[pw-qc] 按 SKU 兜底反查包裹失败: {exc}")
        return []


def _pkg_ids_by_items(db: Session, *, fuzzy: bool = False, **flt) -> List[int]:
    """See the collaboration README for environment and data scope."""
    q = db.query(WarehouseQcItem.package_id)
    for k, v in flt.items():
        col = getattr(WarehouseQcItem, k)
        q = q.filter(col.like(_like(v), escape="\\") if fuzzy else col == v)
    return sorted({r[0] for r in q.all() if r[0]})


def _pkg_ids_by_units(db: Session, *, fuzzy: bool = False, **flt) -> List[int]:
    """从单元反查包裹 —— PTP / 板号 / 交付 SKU 走这条。fuzzy 说明同上。"""
    uq = db.query(WarehouseQcUnit.id)
    for k, v in flt.items():
        col = getattr(WarehouseQcUnit, k)
        uq = uq.filter(col.like(_like(v), escape="\\") if fuzzy else col == v)
    uids = [r[0] for r in uq.all()]
    if not uids:
        return []
    return sorted({
        r[0] for r in
        db.query(WarehouseQcItem.package_id)
        .filter(WarehouseQcItem.unit_id.in_(uids)).all()
        if r[0]
    })


def resolve_packages(db: Session, *, logistics_no: str = "", order_sn: str = "",
                     sku: str = "", ptp_sn: str = "", board_no: str = "") -> List[Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    ids: Optional[List[int]] = None
    pkgs: List[Any] = []
    if (logistics_no or "").strip():
        pkgs = _pkgs_by_logistics(db, normalize_waybill(logistics_no))
    elif (order_sn or "").strip():
        
        
        
        
        sn = order_sn.strip()
        ids = sorted(set(_pkg_ids_by_items(db, order_sn=sn))
                     | set(_pkg_ids_by_matched_orders(db, sn)))  
        if not ids:
            ids = _pkg_ids_by_order_via_erp(db, sn)       
    elif (sku or "").strip():
        
        
        
        
        s = sku.strip()
        ids = sorted(set(_pkg_ids_by_items(db, sku=s))
                     | set(_pkg_ids_by_units(db, target_sku=s)))
        if not ids:
            
            
            ids = _pkg_ids_by_sku_via_erp(db, s)
    elif (ptp_sn or "").strip():
        ids = _pkg_ids_by_units(db, ptp_sn=ptp_sn.strip())
    elif (board_no or "").strip():
        
        
        
        
        
        
        bn = board_no.strip()
        ids = sorted(set(_pkg_ids_by_units(db, board_no=bn))
                     | set(_pkg_ids_by_board_history(db, bn)))
    else:
        return []                       

    if ids is not None:
        pkgs = (
            db.query(WarehousePackage)
            .filter(WarehousePackage.id.in_(ids[:MAX_PACKAGES]))
            .all()
        ) if ids else []
    return pkgs[:MAX_PACKAGES]


def _iso(v):
    return v.isoformat() if v else None


def _where_is_it(pkg, units, items, inbounds) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    spots: List[Dict[str, Any]] = []
    for r in inbounds:
        if r.get("shelf_code"):
            spots.append({"stage": "inbound", "where": "货架 " + r["shelf_code"],
                          "sku": r.get("sku"), "at": r.get("created_at")})
    boarded = {u["board_no"] for u in units if u.get("board_no")}
    for b in sorted(boarded):
        spots.append({"stage": "assembly", "where": "周转板 " + b,
                      "sku": None, "at": None})
    if not spots and units and all(u.get("status") == "已终止" for u in units):
        spots.append({"stage": "exception", "where": "质检已终止 · 转异常处理",
                      "sku": None, "at": None})
    if not spots:
        started = next(
            (u for u in units if u.get("status") != "已终止"
             and u.get("qc_started_at") and u.get("qc_user_name")), None
        )
        picked = next((r for r in items if r.picked_at), None)
        if started:
            spots.append({"stage": "qc", "where": "在 %s 手上" % started["qc_user_name"],
                          "sku": None, "at": started.get("qc_started_at")})
        elif picked:
            spots.append({
                "stage": "qc",
                "where": "等货池（%s %s 取的）" % (
                    picked.picked_by_name or "?",
                    picked.picked_at.strftime("%m-%d %H:%M"),
                ),
                "sku": None, "at": _iso(picked.picked_at),
            })
        elif pkg.staging_location:
            spots.append({"stage": "receiving", "where": "暂存位 " + pkg.staging_location,
                          "sku": None, "at": _iso(pkg.received_at)})
        elif pkg.status in ("质检中", "质检完成"):
            spots.append({"stage": "qc", "where": "质检中", "sku": None, "at": None})
    return {
        "primary": spots[0]["where"] if spots else "位置不明",
        "spots": spots,
    }


def _timeline(pkg, units, items, boards, assembly, inbounds) -> List[Dict[str, Any]]:
    """主干时间线。**只有确实发生过的节点才出现** —— 不给未来节点占位,
    那会让人以为链路走到了那里。
    """
    tl: List[Dict[str, Any]] = []

    def add(stage, what, at, who=None, detail=None):
        if at:
            tl.append({"stage": stage, "what": what, "at": at,
                       "who": who, "detail": detail})

    add("receiving", "收货登记", _iso(pkg.received_at), pkg.received_by_name,
        ("暂存位 " + pkg.staging_location) if pkg.staging_location else None)
    
    picked = min((r.picked_at for r in items if r.picked_at), default=None)
    if picked:
        who = next((r.picked_by_name for r in items if r.picked_at == picked), None)
        add("qc", "取件 · 放入等货池", _iso(picked), who)
    for u in units:
        tag = "%s%s" % (u["target_sku"], "(组合品)" if u["kind"] == "combo" else "")
        
        if u["kind"] == "combo":
            add("qc", "子件到齐 · " + tag, u.get("children_ready_at"))
        add("qc", "开始质检 · " + tag, u.get("qc_started_at"),
            u.get("qc_started_by_name") or u.get("qc_user_name"))
        if u.get("status") == "已终止":
            stop = u.get("termination") or {}
            add("qc", "结束本次质检 · 转异常 · " + tag, stop.get("at"),
                stop.get("by_name"), stop.get("reason"))
        else:
            add("qc", "质检完成 · " + tag, u.get("qc_at"), u.get("qc_user_name"),
                ("可做 %s 套" % u["sets_available"]) if u.get("sets_available") is not None else None)
        
        
        
        
        
        _ob = u.get("review_offline_by_name")
        if _ob:
            add("qc", "运营在系统外确认 · " + tag, u.get("review_at"), _ob,
                "质检 %s 代录%s" % (
                    u.get("review_user_name") or "-",
                    " · " + u["review_offline_note"]
                    if u.get("review_offline_note") else ""))
        else:
            add("qc", "运营确认 · " + tag, u.get("review_at"),
                u.get("review_user_name"), u.get("review_reason") or None)
        
        
        add("qc", "下板 · " + tag, u.get("board_unloaded_at"),
            u.get("board_unloaded_by_name"))
        add("qc", "上板 · " + tag, u.get("board_loaded_at"),
            u.get("board_loaded_by_name"),
            ("周转板 " + u["board_no"]) if u.get("board_no") else None)
    for b in boards:
        add("qc", "封板 " + b["board_no"], b.get("closed_at"), b.get("closed_by_name"))
    for e in assembly:
        add("assembly", ("开始组装" if e["event"] == "start" else "整板完成")
            + " " + e["board_no"], e.get("happened_at"), e.get("operator_name"),
            ("桌号 " + e["table_no"]) if e.get("table_no") else None)
    for r in inbounds:
        add("inbound", "入库上架 · " + str(r.get("sku") or ""), r.get("created_at"),
            r.get("operator_name"),
            "货架 %s · %s 件" % (r.get("shelf_code") or "?", r.get("good_num")))
        done = r.get("offline_completed") or {}
        if done.get("at"):
            detail = "本笔网站待办已结束"
            if done.get("note"):
                detail += " · " + str(done["note"])
            if done.get("reference"):
                detail += " · 参考信息 " + str(done["reference"])
            add("inbound", "已在领星处理（人工确认） · " + str(r.get("sku") or ""),
                done["at"], done.get("by_name"), detail)
    tl.sort(key=lambda x: x["at"])
    return tl


def _table_exists(db: Session, name: str) -> bool:
    """那张表在不在。**别用「查一次看抛不抛异常」代替** —— 没数据时不抛,
    会把「模块没上线」误报成「这票没走到那一步」。"""
    try:
        import sqlalchemy as sa

        return sa.inspect(db.get_bind()).has_table(name)
    except Exception:                                           # noqa: BLE001
        return False


def trace_package(db: Session, pkg) -> Dict[str, Any]:
    """一票货的完整追溯。跨模块**全部只读**,各包一层 try。"""
    items = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == pkg.id)
        .order_by(WarehouseQcItem.id).all()
    )
    uids = sorted({r.unit_id for r in items if r.unit_id})
    unit_rows = (
        db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(uids)).all()
        if uids else []
    )

    from purchase_warehouse.qc import service as qc_service

    units = []
    from .termination import detail as termination_detail

    for u in unit_rows:
        rows = [r for r in items if r.unit_id == u.id]
        units.append({
            "unit_id": u.id, "kind": u.kind, "target_sku": u.target_sku,
            "target_product_name": u.target_product_name,
            "status": u.status, "board_no": u.board_no,
            "termination": termination_detail(db, u.id) if u.status == "已终止" else None,
            "plan_sn": u.plan_sn, "ptp_sn": u.ptp_sn,
            "qc_user_name": u.qc_user_name,
            "qc_started_at": _iso(u.qc_started_at), "qc_at": _iso(u.qc_at),
            "qc_started_by_name": u.qc_started_by_name,
            "children_ready_at": _iso(u.children_ready_at),
            "submitted_by_name": u.submitted_by_name,
            "review_user_name": u.review_user_name,
            "review_at": _iso(u.review_at), "review_reason": u.review_reason,
            "review_offline_by_name": u.review_offline_by_name,
            "review_offline_note": u.review_offline_note,
            "board_loaded_at": _iso(u.board_loaded_at),
            "board_loaded_by_name": u.board_loaded_by_name,
            "board_unloaded_at": _iso(u.board_unloaded_at),
            "board_unloaded_by_name": u.board_unloaded_by_name,
            "sets_available": qc_service.sets_available(rows, u.combo_children_json),
        })

    
    
    
    
    
    bnos = sorted(set(u["board_no"] for u in units if u["board_no"])
                  | set(_board_nos_from_inbound(db, uids)))

    boards = []
    try:
        from purchase_warehouse.qc.models import WarehouseBoard

        if bnos:
            boards = [
                {"board_no": b.board_no, "status": b.status,
                 "closed_by_name": b.closed_by_name, "closed_at": _iso(b.closed_at)}
                for b in db.query(WarehouseBoard)
                .filter(WarehouseBoard.board_no.in_(bnos)).all()
            ]
    except Exception as exc:                                    # noqa: BLE001
        print("[pw-trace] 读板跳过: %s" % exc)

    
    
    
    assembly, assembly_live = [], True
    try:
        from purchase_warehouse.assembly.models import WarehouseAssemblyEvent

        if bnos:
            assembly = [
                {"board_no": e.board_no, "event": e.event, "table_no": e.table_no,
                 "operator_name": getattr(e, "operator_name", None),
                 "happened_at": _iso(e.happened_at)}
                for e in db.query(WarehouseAssemblyEvent)
                .filter(WarehouseAssemblyEvent.board_no.in_(bnos))
                .order_by(WarehouseAssemblyEvent.happened_at).all()
            ]
    except Exception as exc:                                    # noqa: BLE001
        assembly_live = False
        print("[pw-trace] 读组装事件跳过(048 可能还没建表): %s" % exc)

    
    
    
    
    inbounds, inbound_live = [], _table_exists(db, "warehouse_inbound_records")
    try:
        from purchase_warehouse.inbound.models import WarehouseInboundRecord

        if uids and inbound_live:
            inbounds = [
                {"unit_id": r.unit_id, "sku": r.sku, "shelf_code": r.shelf_code,
                 "good_num": r.good_num, "operator_name": r.operator_name,
                 "created_at": _iso(r.created_at),
                 "offline_completed": (r.lingxing_json or {}).get("offline_completed")}
                for r in db.query(WarehouseInboundRecord)
                .filter(WarehouseInboundRecord.unit_id.in_(uids))
                .order_by(WarehouseInboundRecord.id).all()
            ]
    except Exception as exc:                                    # noqa: BLE001
        
        
        inbound_live = False
        print("[pw-trace] 读入库跳过(049 未上线): %s" % exc)

    return {
        "package_id": pkg.id,
        "logistics_no": pkg.logistics_no,
        "parent_logistics_no": next(iter(package_lookup_numbers(pkg)[1:]), None),
        "status": pkg.status,
        "staging_location": pkg.staging_location,
        "company": pkg.company,
        "is_resupply": bool(pkg.is_resupply),
        "received_by_name": pkg.received_by_name,
        "received_at": _iso(pkg.received_at),
        "order_sns": sorted({r.order_sn for r in items if r.order_sn}
                            | {value.get("order_sn") for value in (pkg.matched_orders_json or [])
                               if isinstance(value, dict) and value.get("order_sn")}),
        "location": _where_is_it(pkg, units, items, inbounds),
        "units": units,
        "boards": boards,
        "assembly": assembly,
        "inbounds": inbounds,
        
        "inbound_live": inbound_live,
        
        
        "assembly_live": assembly_live,
        "timeline": _timeline(pkg, units, items, boards, assembly, inbounds),
    }


RECENT_PO_MAX = 100
RECENT_PKG_FACTOR = 4          


def recent_orders(db: Session, *, limit: int = 30, q: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    from . import source as qc_source
    from .models import WarehouseQcItem, WarehouseQcUnit

    qq = (q or "").strip()
    n = max(1, min(int(limit or 30), RECENT_PO_MAX))

    def _iso(v):
        return v.isoformat() if v else None

    
    
    
    complete = True
    pkgs = []
    try:
        with db.begin_nested():
            pkgs = (
                db.query(WarehousePackage)
                .order_by(WarehousePackage.received_at.desc())
                .limit(n * RECENT_PKG_FACTOR)
                .all()
            )
    except Exception as exc:                        # noqa: BLE001
        complete = False
        print(f"[pw-qc] 追溯台读包裹表失败,退回只列质检已知的 PO: {exc}")

    
    mapping: Dict[str, List[str]] = {}
    if pkgs:
        try:
            mapping = qc_source.fetch_orders_by_logistics_nos(
                list({no for p in pkgs for no in package_lookup_numbers(p)}))
        except Exception as exc:                    # noqa: BLE001
            complete = False
            print(f"[pw-qc] 追溯台读 ERP 物流映射失败,退回只列质检已知的 PO: {exc}")

    agg: Dict[str, Dict[str, Any]] = {}

    def _touch(sn):
        return agg.setdefault(sn, {"order_sn": sn, "packages": 0,
                                   "by_status": {}, "sku_count": 0,
                                   "received_at": None, "last_qc_at": None})

    for p in pkgs:
        sns = {sn for no in package_lookup_numbers(p) for sn in mapping.get(no, [])}
        sns.update(value.get("order_sn") for value in (p.matched_orders_json or [])
                   if isinstance(value, dict) and value.get("order_sn"))
        for sn in sns:
            row = _touch(sn)
            row["packages"] += 1
            if p.received_at and (row["received_at"] is None
                                  or p.received_at > row["received_at"]):
                row["received_at"] = p.received_at

    
    known = (
        db.query(WarehouseQcItem.order_sn,
                 func.max(WarehouseQcItem.created_at))
        .filter(WarehouseQcItem.order_sn.isnot(None),
                WarehouseQcItem.order_sn != "")
        .group_by(WarehouseQcItem.order_sn)
        .order_by(func.max(WarehouseQcItem.id).desc())
        .limit(n * RECENT_PKG_FACTOR)
        .all()
    )
    for sn, seen in known:
        row = _touch(sn)
        if row["received_at"] is None:
            row["received_at"] = seen

    if not agg:
        return {"rows": [], "q": qq, "complete": complete}

    sns = list(agg)
    for sn, skus in (
        db.query(WarehouseQcItem.order_sn,
                 func.count(func.distinct(WarehouseQcItem.sku)))
        .filter(WarehouseQcItem.order_sn.in_(sns))
        .group_by(WarehouseQcItem.order_sn).all()
    ):
        agg[sn]["sku_count"] = int(skus or 0)

    for sn, st, cnt, qc_at in (
        db.query(WarehouseQcItem.order_sn, WarehouseQcUnit.status,
                 func.count(func.distinct(WarehouseQcUnit.id)),
                 func.max(WarehouseQcUnit.qc_at))
        .join(WarehouseQcUnit, WarehouseQcUnit.id == WarehouseQcItem.unit_id)
        .filter(WarehouseQcItem.order_sn.in_(sns))
        .group_by(WarehouseQcItem.order_sn, WarehouseQcUnit.status).all()
    ):
        agg[sn]["by_status"][st] = int(cnt or 0)
        if qc_at and (agg[sn]["last_qc_at"] is None
                      or qc_at > agg[sn]["last_qc_at"]):
            agg[sn]["last_qc_at"] = qc_at

    rows = list(agg.values())
    if qq:
        rows = [r for r in rows if qq.lower() in r["order_sn"].lower()]
    
    rows.sort(key=lambda r: (r["last_qc_at"] or r["received_at"]
                             or datetime.min), reverse=True)
    for r in rows:
        r["received_at"] = _iso(r["received_at"])
        r["last_qc_at"] = _iso(r["last_qc_at"])
    return {"rows": rows[:n], "q": qq, "complete": complete}








SEARCH_MIN_CHARS = 2


def search_packages(db: Session, q: str) -> List[Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    s = (q or "").strip()
    if len(s) < SEARCH_MIN_CHARS:
        return []

    ids = set()
    
    ids |= {p.id for p in _pkgs_by_logistics(db, s, fuzzy=True) if p.id}
    order_ids = set(_pkg_ids_by_items(db, fuzzy=True, order_sn=s))
    ids |= order_ids
    ids |= set(_pkg_ids_by_items(db, fuzzy=True, sku=s))
    
    
    ids |= set(_pkg_ids_by_units(db, fuzzy=True, target_sku=s))
    ids |= set(_pkg_ids_by_units(db, fuzzy=True, ptp_sn=s))
    ids |= set(_pkg_ids_by_units(db, fuzzy=True, board_no=s))
    ids |= set(_pkg_ids_by_board_history(db, s, fuzzy=True))
    
    
    if order_ids or not ids:
        ids |= set(_pkg_ids_by_matched_orders(db, s))

    if not ids:
        
        
        ids |= set(_pkg_ids_by_order_via_erp(db, s))
        if not ids:
            ids |= set(_pkg_ids_by_sku_via_erp(db, s))

    if not ids:
        return []
    return (
        db.query(WarehousePackage)
        .filter(WarehousePackage.id.in_(sorted(ids)[:MAX_PACKAGES]))
        .all()
    )


def _trace_result(db, pkgs, *, query=None, **metadata):
    from .trace_exceptions import collect
    from purchase_warehouse.receiving.models import WarehousePackage

    return {**metadata, "count": len(pkgs), "truncated": len(pkgs) >= MAX_PACKAGES,
            "packages": [trace_package(db, p) for p in pkgs],
            "exception_trace": collect(db, pkgs, query=query, label=metadata.get("label"),
                package_table=WarehousePackage.__tablename__)}


def search(db: Session, q: str) -> Dict[str, Any]:
    """与 `trace()` 同形状的返回体,前端一套渲染代码通吃。"""
    pkgs = search_packages(db, q)
    return _trace_result(db, pkgs, q=(q or "").strip(), min_chars=SEARCH_MIN_CHARS,
                         query={"kind": "text", "value": (q or "").strip(), "fuzzy": True})


def resolve_label(db: Session, *, kind: str, value: str) -> Dict[str, Any]:
    """标签身份只读映射到包裹；URL 与凭证必须在浏览器本地剥离。"""
    from purchase_warehouse.receiving.models import WarehousePackage

    v = (value or "").strip()
    if kind not in {"text", "package", "unit", "kid", "board"}:
        raise ValueError("不支持的追溯标签类型")
    if not v or len(v) > 200 or any(c in v for c in ("://", "?", "#", "\n", "\r")):
        raise ValueError("请扫描仓库标签或输入单号，不要提交完整二维码地址")
    text_lookup = kind == "text"
    label = {"kind": kind, "value": v}
    pkgs = []
    if kind in {"text", "package"}:
        
        pkgs = _pkgs_by_logistics(db, v)[:MAX_PACKAGES]
        if pkgs:
            label["kind"] = "package"
        elif kind == "text" and v.isascii() and v.isdigit() and len(v) <= 8:
            kind = "unit"
        elif kind == "text":
            pkgs = search_packages(db, v)
    if kind in {"unit", "kid"}:
        if not v.isascii() or not v.isdigit() or not 0 < int(v) <= 9223372036854775807:
            raise ValueError("标签编号不正确，请核对单元号或子件号")
        ident = int(v)
        label.update(kind=kind, value=str(ident))
        if kind == "unit":
            
            rows = db.query(WarehouseQcItem.package_id).filter(
                WarehouseQcItem.unit_id == ident).distinct().all()
            label["unit_id"] = ident
        else:
            row = db.query(WarehouseQcItem).filter(WarehouseQcItem.id == ident).first()
            rows = [(row.package_id,)] if row and row.package_id else []
            label["qc_item_id"] = ident
            if row and row.unit_id:
                label["unit_id"] = row.unit_id
            if row:
                label.update(sku=row.sku, status=row.status)
        ids = sorted({r[0] for r in rows if r[0]})
        pkgs = (db.query(WarehousePackage).filter(
            WarehousePackage.id.in_(ids[:MAX_PACKAGES])).all()) if ids else []
    elif kind == "board":
        if len(v) > 64:
            raise ValueError("板号过长，请核对标签")
        pkgs = resolve_packages(db, board_no=v)
        label["board_no"] = v
    if text_lookup and kind == "unit" and not pkgs:
        pkgs = search_packages(db, v)
        label = {"kind": "text", "value": v}
    return _trace_result(db, pkgs, label=label, q=v, min_chars=SEARCH_MIN_CHARS,
        query={"kind": "text", "value": v, "fuzzy": True} if label["kind"] == "text" else None)


def trace(db: Session, **kw) -> Dict[str, Any]:
    pkgs = resolve_packages(db, **kw)
    kind = "order_sn" if kw.get("order_sn") else "sku" if kw.get("sku") else None
    return _trace_result(db, pkgs, query={"kind": kind, "value": kw.get(kind, "")} if kind else None)













URGENT_AUTO = "auto"          
URGENT_MANUAL = "manual"      


def urgent_after_hours() -> int:
    """阈值,配置项(愿景原文「阈值做成配置项」)。默认 12 小时。"""
    from config import config

    cfg = (config.get("purchase_warehouse") or {}).get("qc_urgent") or {}
    try:
        return max(int(cfg.get("urgent_after_hours") or 12), 1)
    except (TypeError, ValueError):
        return 12


def _manual_flags(db: Session, package_ids) -> Dict[int, Any]:
    """{package_id: 未撤销的加急标记}。撤销了的不算,但行还留着(追责用)。"""
    if not package_ids:
        return {}
    from purchase_warehouse.qc.models import WarehouseQcUrgentFlag

    try:
        rows = (
            db.query(WarehouseQcUrgentFlag)
            .filter(WarehouseQcUrgentFlag.package_id.in_(list(package_ids)),
                    WarehouseQcUrgentFlag.cancelled_at.is_(None))
            .order_by(WarehouseQcUrgentFlag.id.desc()).all()
        )
    except Exception as exc:                                    # noqa: BLE001
        print("[pw-qc] 读加急标记跳过(表可能还没建): %s" % exc)
        return {}
    out: Dict[int, Any] = {}
    for r in rows:
        out.setdefault(r.package_id, r)          
    return out


def urgent_queue(db: Session, *, limit: int = 100) -> Dict[str, Any]:
    """加急队列 —— **还没质检完**的包裹里,哪些该优先做。

    排序(愿景 §5.2 说「多个加急件的排序规则」它自己没定,这里定成):
      1. 人工催办的排在自动加急前面 —— 客户在等,比「放久了」更急
      2. 同类之间按**等得最久的在前**(人工按催办时刻,自动按收货时刻)

    只回**待办**的:已质检完成的包裹不该再出现在队列里,哪怕它曾经加急过。
    """
    from datetime import datetime, timedelta

    from purchase_warehouse.receiving.models import WarehousePackage

    hours = urgent_after_hours()
    cutoff = datetime.now() - timedelta(hours=hours)
    from .termination import finished_package_ids

    pkgs = (
        db.query(WarehousePackage)
        .filter(WarehousePackage.status.in_(("已签收", "质检中")))
        .filter(~WarehousePackage.id.in_(finished_package_ids(db)))
        .order_by(WarehousePackage.received_at)
        .limit(1000).all()
    )
    flags = _manual_flags(db, [p.id for p in pkgs])

    out: List[Dict[str, Any]] = []
    for p in pkgs:
        f = flags.get(p.id)
        overdue = bool(p.received_at and p.received_at <= cutoff)
        if not f and not overdue:
            continue
        waited = None
        if p.received_at:
            waited = round((datetime.now() - p.received_at).total_seconds() / 3600, 1)
        out.append({
            "package_id": p.id,
            "logistics_no": p.logistics_no,
            "status": p.status,
            
            "staging_location": p.staging_location,
            "company": p.company,
            "received_at": _iso(p.received_at),
            "waited_hours": waited,
            "source": URGENT_MANUAL if f else URGENT_AUTO,
            "reason": f.reason if f else ("收货已满 %d 小时未质检完" % hours),
            "marked_by_name": f.marked_by_name if f else None,
            "marked_at": _iso(f.marked_at) if f else None,
        })

    out.sort(key=lambda x: (
        0 if x["source"] == URGENT_MANUAL else 1,        
        x["marked_at"] or x["received_at"] or "",        
    ))
    return {"urgent_after_hours": hours, "count": len(out), "items": out[:limit]}


def mark_urgent(db: Session, package_id: int, reason: str, user) -> Dict[str, Any]:
    """客户催办 —— 人工把一个包裹标成加急。

    幂等:已经标过且没撤销,就更新原因、不新建行。

    返回里的 `created` = 这一下**新建了标记行**(批次 F4)。router 只在它为 True 时
    推加急通知 —— 再按一次只改原因,不该再把名单上的人喊一遍。
    """
    from purchase_warehouse.qc.models import WarehouseQcUrgentFlag
    from purchase_warehouse.receiving.models import WarehousePackage

    
    
    
    pkg = db.get(WarehousePackage, package_id, with_for_update=True)
    if pkg is None:
        raise ValueError("包裹不存在")
    if pkg.status not in ("已签收", "质检中"):
        raise ValueError(f"该包裹已经是「{pkg.status}」,不用再催了")

    uid, uname = _who_name(user)
    row = (
        db.query(WarehouseQcUrgentFlag)
        .filter(WarehouseQcUrgentFlag.package_id == package_id,
                WarehouseQcUrgentFlag.cancelled_at.is_(None))
        .one_or_none()
    )
    created = row is None
    if created:
        row = WarehouseQcUrgentFlag(
            package_id=package_id, logistics_no=pkg.logistics_no,
            reason=(reason or "").strip() or None,
            marked_by=uid, marked_by_name=uname,
        )
        db.add(row)
    else:
        row.reason = (reason or "").strip() or row.reason
    db.flush()
    return {"package_id": package_id, "flag_id": row.id, "urgent": True, "reason": row.reason,
            "marked_by_name": row.marked_by_name, "created": created}


def cancel_urgent(db: Session, package_id: int, user) -> Dict[str, Any]:
    """撤销催办。**不删行** —— 谁在什么时候催的、什么时候撤的,是追责依据。"""
    from datetime import datetime

    from purchase_warehouse.qc.models import WarehouseQcUrgentFlag
    from purchase_warehouse.receiving.models import WarehousePackage

    db.get(WarehousePackage, package_id, with_for_update=True)
    _uid, uname = _who_name(user)
    rows = (
        db.query(WarehouseQcUrgentFlag)
        .filter(WarehouseQcUrgentFlag.package_id == package_id,
                WarehouseQcUrgentFlag.cancelled_at.is_(None)).with_for_update().all()
    )
    for r in rows:
        r.cancelled_at = datetime.now()
        r.cancelled_by_name = uname
    db.flush()
    return {"package_id": package_id, "urgent": False, "cancelled": len(rows)}


def _who_name(user):
    return (
        getattr(user, "id", None),
        getattr(user, "full_name", None) or getattr(user, "username", None),
    )
