"""质检 service —— 取数(Q2)。

三个函数,职责严格分开:

    precheck_package   只查本库,毫秒级          ← 扫码那一下调它
    snapshot_items     跨库拉 ERP 明细落快照     ← 扫码之后异步调
    sibling_packages   同 PO 的兄弟包裹提示       ← 跨库 + 本库,异步调

🔴 **绝不能把 snapshot / sibling 塞进扫码那一下。** 换成 ERP 表之后查询本身只要 2ms,
   但**源库主机不可达时要等满 connect_timeout=5** —— 现场快门不能压在这上面。
   收货侧就是这么拆的(/precheck 与 /lookup 两个端点),质检照办。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import config
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from purchase_warehouse.navigation import product_confirmation_url
from purchase_warehouse.qc import source as qc_source
from purchase_warehouse.qc import procurement, arrival_scope
from purchase_warehouse.qc.models import (
    QC_WRITABLE_BOARD_STATUSES,
    WarehouseBoard,
    WarehouseQcItem,
)
from purchase_warehouse.source import is_scannable_logistics
from purchase_warehouse.waybills import package_lookup_numbers, parse_waybill

import logging





logger = logging.getLogger(__name__)

Lookup = Callable[[str], List[Dict[str, Any]]]


def _order_sns(pkg) -> List[str]:
    """从收货包裹上取 PO 号。

    收货把匹配结果存成 matched_orders_json = [{order_sn, sku_count, supplier_name}, ...]。
    """
    out: List[str] = []
    for row in (getattr(pkg, "matched_orders_json", None) or []):
        sn = (row or {}).get("order_sn")
        if sn and sn not in out:
            out.append(sn)
    return out


def packages_for_logistics_numbers(db: Session, numbers) -> List[Any]:
    """ERP号可对应多个子箱；母号只有已确认的关系才可用于关联。"""
    from purchase_warehouse.receiving.models import WarehousePackage

    wanted = {str(no).strip() for no in numbers if no and str(no).strip()}
    if not wanted:
        return []
    candidates = db.query(WarehousePackage).filter(or_(
        WarehousePackage.logistics_no.in_(wanted),
        WarehousePackage.parent_logistics_no.in_(wanted),
    )).order_by(WarehousePackage.id).all()
    return [p for p in candidates if wanted.intersection(package_lookup_numbers(p))]


def precheck_package(db: Session, logistics_no: Optional[str]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    
    
    
    from .resupply_work import package_links
    from .home import _hours_since, _iso
    from .trace import _manual_flags, urgent_after_hours

    raw = (logistics_no or "").strip()
    if not raw:
        return {"found": False, "logistics_no": "", "identity_status": "new"}
    code = parse_waybill(raw)
    no = code["number"]
    from purchase_warehouse.receiving.service import find_package_by_number
    pkg = find_package_by_number(db, no) if no else None
    family_number = pkg.logistics_no if pkg is not None else no
    family = [p for p in db.query(WarehousePackage).filter(
        WarehousePackage.parent_logistics_no == family_number).order_by(WarehousePackage.id).all()
        if family_number in package_lookup_numbers(p)[1:]]
    if family:
        
        candidates = ([pkg] if pkg is not None else []) + family
        return {"found": False, "logistics_no": no,
                "identity_status": "needs_confirmation" if pkg is not None else "family",
                "family_packages": [{"package_id": p.id, "logistics_no": p.logistics_no,
                                     "staging_location": p.staging_location, "status": p.status}
                                    for p in candidates]}
    if pkg is None:
        return {"found": False, "logistics_no": no, "identity_status": "new",
                "needs_parent_number": code["kind"] == "child"}

    package_rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == pkg.id)
        .all()
    )
    snapshotted = len(package_rows)
    from purchase_warehouse.receiving.progress import package_order_progress

    hours = urgent_after_hours()
    flag = _manual_flags(db, [pkg.id]).get(pkg.id)
    overdue = bool(
        pkg.received_at
        and pkg.received_at <= datetime.now() - timedelta(hours=hours)
    )
    
    open_pkg = pkg.status in ("已签收", "质检中")
    urgent = bool(open_pkg and (flag or overdue))
    urgent_reason = None
    if urgent:
        urgent_reason = (flag.reason if flag
                         else "收货已满 %d 小时未质检完" % hours)

    return {
        "found": True,
        "identity_status": "exact",
        "logistics_no": pkg.logistics_no,
        "no_source": pkg.no_source,
        "parent_logistics_no": next(iter(package_lookup_numbers(pkg)[1:]), None),
        "package_id": pkg.id,
        "staging_location": pkg.staging_location,
        
        
        "company": pkg.company,
        "received_at": _iso(pkg.received_at),
        "waited_hours": _hours_since(pkg.received_at),
        "urgent": urgent,
        
        "urgent_reason": urgent_reason,
        
        
        "urgent_flagged": bool(flag),
        "urgent_flag_id": flag.id if flag else None,
        "urgent_flagged_by_name": flag.marked_by_name if flag else None,
        
        
        "status": pkg.status,
        "registration_cancelled": bool(pkg.registration_cancelled_at),
        "arrival_status": pkg.arrival_status,
        "match_status": pkg.match_status,
        "order_sns": _order_sns(pkg),
        
        
        "resupply_goods_links": package_links(db, pkg.id),
        "is_resupply": bool(getattr(pkg, "is_resupply", False)),
        "resolution_id": getattr(pkg, "resolution_id", None),
        "snapshotted": snapshotted,
        "pending_items": sum(r.status not in ("质检完成", "已终止") for r in package_rows),
        "order_progress": package_order_progress(db, [pkg]).get(pkg.id, []),
    }


def snapshot_items(
    db: Session, package_id: int, lookup: Optional[Lookup] = None
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    pkg = (db.query(WarehousePackage)
           .filter(WarehousePackage.id == package_id)
           .with_for_update().populate_existing().one_or_none())
    if pkg is None:
        raise ValueError("包裹不存在")
    if pkg.registration_cancelled_at is not None:
        raise ValueError("这条收货登记已撤销，请先恢复原记录，不重复取件")

    rows: List[Dict[str, Any]] = []
    unreachable = False
    used_key: Optional[str] = None
    scope = procurement.selected_items(pkg)
    try:
        for number in ([] if scope is not None else package_lookup_numbers(pkg)):
            if is_scannable_logistics(number):
                used_key = number
                rows = (lookup or qc_source.fetch_items_by_logistics)(number)
                if rows:
                    break
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        if scope is not None:
            used_key = ",".join(_order_sns(pkg))
            rows = procurement.fetch_selected_rows(pkg, lookup or qc_source.fetch_items_by_order_sn)
        elif not rows:
            for sn in _order_sns(pkg):
                used_key = sn
                
                rows.extend((lookup or qc_source.fetch_items_by_order_sn)(sn))
    except Exception as exc:  # noqa: BLE001
        
        print(f"[pw-qc] ERP 采购明细拉取失败(可重试): {exc}")
        unreachable = True
        rows = []

    created = _add_snapshot_rows(db, pkg, rows)
    units = ensure_units(db, pkg.id, scope_change=scope is not None)
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "prepare_package", pkg.id)
    return {
        "package_id": pkg.id,
        "created": created,
        "source_unreachable": unreachable,
        "lookup_key": used_key,
        "units": units["units"],
        "combo_unavailable": units["combo_unavailable"],
    }


def _add_snapshot_rows(db: Session, pkg, rows) -> int:
    known = {(r.order_sn, r.item_id) for r in db.query(WarehouseQcItem)
             .filter(WarehouseQcItem.package_id == pkg.id).all()}
    created = 0
    for row in rows:
        item_id = row.get("item_id")
        source_identity = (row.get("order_sn"), item_id)
        if item_id is None or source_identity in known:
            continue          
        known.add(source_identity)
        db.add(
            WarehouseQcItem(
                package_id=pkg.id,
                logistics_no=pkg.logistics_no,
                order_sn=row.get("order_sn"),
                item_id=item_id,
                sku=row.get("sku"),
                product_name=row.get("product_name"),
                supplier_name=row.get("supplier_name"),
                supplier_id=row.get("supplier_id"),
                
                
                quantity_expected=int(row.get("quantity_expected") or 0),
                plan_sn=row.get("plan_sn"),
                
                wid=row.get("wid"),
                warehouse_name=row.get("warehouse_name"),
                status="待质检",
            )
        )
        created += 1

    db.flush()
    return created


def assert_package_procurement_editable(db: Session, pkg) -> None:
    procurement.assert_editable(db, pkg)


def rebuild_package_procurement_scope(db: Session, pkg, *, source_rows=None):
    return procurement.rebuild(db, pkg, source_rows=source_rows)














_MISSING_PTP_NOTE = (
    "这批是组合品,但没有加工计划(PTP)。请联系采购补建后再上板 —— "
    "没有加工计划,组装不知道要装成什么。下面的子件清单来自产品档案,仅供催办参考。"
)









PHOTO_KINDS = ("top", "dimension_lw", "dimension_h", "weight")
PHOTO_KIND_LABELS = {
    "top": "产品俯视图",
    "dimension_lw": "包装尺寸图·长宽(带卷尺读数)",
    "dimension_h": "包装尺寸图·高(带卷尺读数)",
    "weight": "称重图(带电子秤读数)",
}





PHOTO_KIND_ALIASES = {"dimension": "dimension_lw"}


def photo_urls(photos) -> List[str]:
    """样品照 → 纯 URL 列表。**两种形状都吃**。

    老品/历史数据是 `["http://...", ...]`,新品分类后是
    `[{"url": "...", "kind": "top"}, ...]`。回写领星、算指纹都只关心 URL,
    所以在这里收口,不让两种形状漏到下游去各自判一遍。
    """
    out: List[str] = []
    for p in (photos or []):
        u = p.get("url") if isinstance(p, dict) else p
        if u and str(u).strip():
            from local_image_store import absolute_public_url
            out.append(absolute_public_url(str(u).strip()))
    return out


def missing_photo_kinds(photos) -> List[str]:
    """新品还缺哪几类照片(中文名)。全齐返回 []。

    **不用来拦提交** —— 领星查询失败时我们 fail-closed 当新品(见 resolve_is_new),
    此时硬拦会让接口一抖仓库就干不了活。缺的类别写进给运营的通知里,由人决定。
    """
    got = {
        PHOTO_KIND_ALIASES.get(p.get("kind"), p.get("kind"))
        for p in (photos or [])
        if isinstance(p, dict) and p.get("url") and p.get("kind")
    }
    return [PHOTO_KIND_LABELS[k] for k in PHOTO_KINDS if k not in got]


def unit_note(u) -> Optional[str]:
    if u.plan_source != "missing_ptp":
        return None
    
    
    who = (u.plan_purchaser or "").strip()
    return _MISSING_PTP_NOTE + (f"这批的采购是 {who}。" if who else "")


def _unit_brief(u) -> Dict[str, Any]:
    return {
        "note": unit_note(u),
        "id": u.id,
        "inspection_round": u.inspection_round,
        "evidence_version": unit_evidence_version(u),
        "kind": u.kind,
        "target_sku": u.target_sku,
        "target_product_name": u.target_product_name,
        "plan_sn": u.plan_sn,
        "plan_creator": u.plan_creator,
        "plan_purchaser": u.plan_purchaser,
        "ptp_sn": u.ptp_sn,
        "plan_source": u.plan_source,
        "plan_sync_time": u.plan_sync_time.isoformat() if u.plan_sync_time else None,
        "status": u.status,
        "board_no": u.board_no,
        
        
        
        
        
        "package_spec": u.package_spec,
        "assembly_note": u.assembly_note,
        
        
        "package_materials": list(u.package_materials_json or []),
        "special_packings": list(u.special_packings_json or []),
        "special_cases": list(u.special_cases_json or []),
        "children": list(u.combo_children_json or []),
        
        "is_new_product": bool(u.is_new_product),
        "review_user_name": u.review_user_name,
        "review_at": u.review_at.isoformat() if u.review_at else None,
        "review_reason": u.review_reason,
        
        
        "review_offline_by_name": u.review_offline_by_name,
        "review_offline_note": u.review_offline_note,
        
        
        "qc_started_at": u.qc_started_at.isoformat() if u.qc_started_at else None,
        "qc_started_by_name": u.qc_started_by_name,
        "children_ready_at": (
            u.children_ready_at.isoformat() if u.children_ready_at else None
        ),
        "submitted_by_name": u.submitted_by_name,
        "qc_user_name": u.qc_user_name,
        
        "ptp_urged_at": u.ptp_urged_at.isoformat() if u.ptp_urged_at else None,
        "ptp_urged_by_name": u.ptp_urged_by_name,
        
        "board_loaded_at": u.board_loaded_at.isoformat() if u.board_loaded_at else None,
        "board_loaded_by_name": u.board_loaded_by_name,
    }


def _upsert_unit(db: Session, got: Dict[str, Any], row) -> Any:
    """按 (plan_sn, target_sku) 找待检范围；原范围固定后的到货另开待检轮。

    组合品的子件跨包裹时,第二个包裹会在这里**命中已有单元**而不是新建 ——
    尚未正式开工时可以归集同次配套；已有作业、送审或交接均不扩大原范围。
    """
    from .models import WarehouseQcUnit

    plan_sn = got.get("plan_sn") or row.plan_sn
    
    target_sku = got.get("target_sku") or row.sku
    if not target_sku:
        return None

    
    
    procurement.lock_round(db, plan_sn, target_sku)
    unit = (
        db.query(WarehouseQcUnit)
        .filter(
            WarehouseQcUnit.plan_sn == plan_sn,
            WarehouseQcUnit.target_sku == target_sku,
        )
        .with_for_update()
        .populate_existing()
        .order_by(WarehouseQcUnit.inspection_round.desc())
        .first()
    )
    next_round = (unit.inspection_round or 1) + 1 if unit is not None else 1
    from .quantity_operations import work_finished
    if unit is not None and (arrival_scope.fixed(unit) or work_finished(db, unit.id)):
        unit = None
    if unit is not None:
        
        if unit.wid is None and row.wid is not None:
            unit.wid, unit.warehouse_name = row.wid, row.warehouse_name
        elif row.wid is not None and unit.wid != row.wid and not unit.warehouse_mixed:
            
            unit.warehouse_mixed = True
            print(f"[pw-qc] 单元 {unit.id} 的子件跨仓:{unit.wid} vs {row.wid}")
        return unit

    unit = WarehouseQcUnit(
        inspection_round=next_round,
        wid=row.wid,
        warehouse_name=row.warehouse_name,
        kind=got.get("kind") or "single",
        target_sku=target_sku,
        target_product_name=got.get("target_product_name") or row.product_name,
        plan_sn=plan_sn,
        plan_creator=got.get("plan_creator"),
        plan_purchaser=got.get("plan_purchaser"),
        plan_remark=got.get("plan_remark"),
        ptp_sn=got.get("ptp_sn"),
        ptp_id=got.get("ptp_id"),
        combo_children_json=list(got.get("children") or []),
        plan_source=got.get("plan_source") or "none",
        
        plan_sync_time=got.get("sync_time"),
        status="待质检",
    )
    db.add(unit)
    db.flush()
    return unit


def ensure_units(
    db: Session,
    package_id: int,
    *,
    resolve: Optional[Callable[[str], Dict[str, Any]]] = None,
    scope_change: bool = False,
) -> Dict[str, Any]:
    """给这个包裹里还没挂单元的点数行建/挂质检单元。

    🔴 **组合品识别失败时不建单元、不挂 unit_id、不退化成 single。**
       「查过了、是单品」与「没查成」必须分得开 —— 退化成 single 会让质检员
       在不知情的情况下把组合品当散货做掉(设计 §4.3)。
       失败只标 combo_unavailable=True,**质检本身照常进行**。

    幂等:已挂 unit_id 的行直接跳过,重复调用不产生新单元。
    """
    if resolve is None:
        from .combo_source import resolve_combo as resolve

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == package_id)
        .order_by(WarehouseQcItem.item_id)
        .all()
    )

    unavailable = False
    touched: Dict[int, Any] = {}
    for row in rows:
        if row.unit_id:
            continue
        try:
            got = resolve(row.plan_sn or "", row.order_sn or "")
        except Exception as exc:  # noqa: BLE001
            
            print(f"[pw-qc] 组合品识别跳过(不影响质检): {exc}")
            unavailable = True
            continue
        
        
        unit = _upsert_unit(db, got, row)
        if unit is None:
            continue
        row.unit_id = unit.id
        touched[unit.id] = unit

    return {
        "units": [_unit_brief(u) for u in touched.values()],
        "combo_unavailable": unavailable,
    }


def pick_package(db: Session, package_id: int, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    
    pkg = (db.query(WarehousePackage).filter_by(id=package_id)
           .with_for_update().populate_existing().one_or_none())
    if pkg is None:
        raise ValueError("包裹不存在")
    if pkg.registration_cancelled_at is not None:
        raise ValueError("这条收货登记已撤销，请先恢复原记录，不重复取件")
    has_later_goods = db.query(WarehouseQcItem.id).filter(
        WarehouseQcItem.package_id == package_id, WarehouseQcItem.quantity_segment > 0,
        WarehouseQcItem.status.in_(("待质检", "质检中"))).first() is not None
    if pkg.status not in ("已签收", "质检中") and not has_later_goods:
        raise ValueError(
            f"该包裹当前是「{pkg.status}」,不能取件 —— "
            "只有已签收的货才在暂存位上等着。"
        )

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == package_id)
        .all()
    )
    if not rows:
        raise ValueError("这个包裹还没拉明细,先扫一次快递单号")

    uid, uname = _who(user)
    now = datetime.now()            
    for r in rows:
        if has_later_goods and r.status not in ("待质检", "质检中"):
            continue
        if r.picked_at is None:
            r.picked_by, r.picked_by_name, r.picked_at = uid, uname, now
    db.flush()

    
    if pkg.status in ("已签收", "质检中"):
        _set_package_status(db, package_id, "质检中")
    picked = [r.picked_at for r in rows if r.picked_at]
    return {
        "package_id": package_id,
        "status": pkg.status,
        "picked_by_name": (rows[0].picked_by_name if rows else uname),
        "picked_at": min(picked).isoformat() if picked else None,
        "units": len({r.unit_id for r in rows if r.unit_id}),
    }


def precheck_item(db: Session, qc_item_id: int, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    row = _lock_item_for_edit(db, qc_item_id)
    if row.unit_id:
        from .quantity_operations import assert_active_work
        assert_active_work(db, row.unit_id)
    unit = db.get(WarehouseQcUnit, row.unit_id) if row.unit_id else None
    if unit is None or unit.kind != "combo":
        raise ValueError("仅组合品子件需要预检，独立品可直接质检")
    if row.status == "质检完成":
        raise ValueError("该子件已完成质检，无需预检")

    uid, uname = _who(user)
    row.precheck_at = datetime.now()     
    row.precheck_by, row.precheck_by_name = uid, uname
    db.flush()
    return _item_brief(row, unit_status=unit.status, unit_board_no=unit.board_no,
                       unit_kind=unit.kind, unit_target_sku=unit.target_sku)


def sync_package_status(db: Session, package_id: Optional[int]) -> Optional[str]:
    """把包裹状态推到质检域内的下一态(设计 §6)。

    从这个包裹的点数行**派生**,不由调用方指定:
      - 有任何一行进了质检中/质检完成 → 至少「质检中」
      - 全部质检完成                   → 「质检完成」

    两道闸,照 assembly/service.py 的 _set_board_status:
      ① **写白名单** —— 越界即 ValueError(写了别人域里的值是编码错误,不 fail-soft)
      ② **写前置状态校验** —— 白名单防不了「把状态写回去」。当前已是目标值 = 幂等跳过;
         其余(如已入库、或反向)只**跳过回填并打日志**,不阻断质检

    🔴 这是**跨模块写**(warehouse_packages 归收货 045),必须包 SAVEPOINT ——
       PG 上一条语句报错会把整个事务打成 aborted,裸 try/except 的「降级」反而必挂,
       随后的 commit 等价于 ROLLBACK、刚 flush 的质检行静默消失而接口返回 200。
       **SQLite 没有这条规矩,单测全绿证明不了 PG 上安全。**
    """
    from .models import QC_PACKAGE_STATUS_PRECONDITION, QC_WRITABLE_PACKAGE_STATUSES

    if not package_id:
        return None

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.package_id == package_id)
        .all()
    )
    if not rows:
        return None
    if all(r.status == "质检完成" for r in rows):
        target = "质检完成"
    elif any(r.status in ("质检中", "质检完成") for r in rows):
        target = "质检中"
    else:
        return None

    return _set_package_status(db, package_id, target)


def _set_package_status(db: Session, package_id: int, target: str) -> Optional[str]:
    """把包裹状态写成 target —— **跨模块写的唯一出口**。

    两道闸 + SAVEPOINT 都在这里,`sync_package_status`(派生)和 `start_qc`(显式)
    共用它,别再写第二套:白名单漏一处就等于质检能写进别人域里的值。
    """
    from .models import QC_PACKAGE_STATUS_PRECONDITION, QC_WRITABLE_PACKAGE_STATUSES

    if target not in QC_WRITABLE_PACKAGE_STATUSES:      
        raise ValueError(f"质检不能把包裹状态写成「{target}」")

    try:
        with db.begin_nested():                          
            from purchase_warehouse.receiving.models import WarehousePackage

            pkg = db.get(WarehousePackage, package_id)
            if pkg is None:
                return None
            if pkg.status == target:
                return target                            
            if pkg.status not in QC_PACKAGE_STATUS_PRECONDITION[target]:  
                print(f"[pw-qc] 包裹状态回填跳过:当前「{pkg.status}」不是「{target}」的前驱")
                return pkg.status
            pkg.status = target
            db.flush()
            return target
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 包裹状态回填跳过(不影响质检): {exc}")
        return None














def packages_by_order_sns(db: Session, order_sns) -> Dict[str, List[Any]]:
    """**一次查完**一批采购单号对应的已登记包裹。返回 {order_sn: [pkg, ...]}。

    🔴 **首页那几个池子必须走这条,不能逐个子件查。** 逐个查是
       「一个单元 2-5 个子件、各一次 LIKE」—— 单看一个单元没问题,
       首页要算几十个单元的到齐情况,就是几百次全表 LIKE,页面直接卡死。

    采购单号只存在 `matched_orders_json` 里,跨方言没有统一的 JSON 查法,
    故用文本 LIKE 兜 —— 这是收货侧 `build_package_query` 已有的惯用法,照抄不另发明。

    🔴 跨模块读**必须包 SAVEPOINT**:PG 上一条语句报错会把整个事务打成 aborted,
       裸 try/except 的「降级」反而必挂。SQLite 没有这条规矩,单测全绿证明不了。

    ⚠️ 查不成时返回**空 dict**,调用方要把它当「不知道」而不是「都没到货」——
       与 combo_source 的三态纪律同一个道理。
    """
    from sqlalchemy import Text, cast, or_

    from purchase_warehouse.receiving.models import WarehousePackage

    sns = sorted({(x or "").strip() for x in (order_sns or []) if (x or "").strip()})
    if not sns:
        return {}
    try:
        with db.begin_nested():
            rows = (
                db.query(WarehousePackage)
                .filter(or_(*[
                    cast(WarehousePackage.matched_orders_json, Text).ilike(f'%"{sn}"%')
                    for sn in sns
                ]))
                .order_by(WarehousePackage.id)
                .all()
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 收货包裹批量查询跳过(不影响质检): {exc}")
        return {}

    
    
    
    
    
    
    
    out: Dict[str, List[Any]] = {sn: [] for sn in sns}
    for pkg in rows:
        for o in (pkg.matched_orders_json or []):
            sn = ((o or {}).get("order_sn") or "").strip() if isinstance(o, dict) else ""
            if sn in out:
                out[sn].append(pkg)
    return out


def _packages_by_order_sn(db: Session, order_sn: str, *, sku=None) -> List[Any]:
    """单个采购单号 → 已登记收货的包裹。

    **只是批量版的一个特例** —— 故意不另写一份实现:两份 LIKE 逻辑迟早分叉,
    而分叉的症状是「详情页说到齐了、首页说没到齐」,现场没法判断信谁。
    """
    sn = (order_sn or "").strip()
    if not sn:
        return []
    packages = packages_by_order_sns(db, [sn]).get(sn, [])
    return [p for p in packages if sku is None or procurement.package_contains_sku(p, sn, sku)]


def refresh_missing_ptp(db: Session, unit, *, resolve=None) -> bool:
    """给「缺加工计划」的单元重查一次,查到了就把它修正过来。返回是否改了。

    **为什么需要**:`ensure_units` 为了防重复,见到点数行已经挂了单元就跳过 ——
    这条规矩顺带把「重新查一次加工计划」也挡掉了。于是催办这条链是断的:
    质检员催了、采购补建了、同步也拉到了,但单元还停在建卡片那一刻的样子,
    屏幕上永远还是那句「缺加工计划」,质检员会以为采购没办、再催一遍。

    **只对 `missing_ptp` 的单元重查**,`ptp` 的不动 —— 已经定下来的子件清单是
    快照,该稳的要稳(加工计划每晚重灌,实时查会让历史记录跟着变)。

    ⚠️ 本函数**有写副作用**,由 `unit_readiness` 在质检员打开这一单时触发 ——
    那正好是「催办有没有结果」被关心的时刻,不需要现场多做任何动作。
    整段 fail-soft:查不到 / 源挂了都保持原样,不抛。
    """
    if unit is None or unit.plan_source != "missing_ptp":
        return False
    if resolve is None:
        from .combo_source import resolve_combo as resolve

    row = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .order_by(WarehouseQcItem.item_id)
        .first()
    )
    try:
        got = resolve(unit.plan_sn or "", (row.order_sn if row else "") or "")
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 重查加工计划跳过(不影响质检): {exc}")
        return False
    if not got or got.get("plan_source") != "ptp":
        return False

    unit.ptp_id = got.get("ptp_id")
    unit.ptp_sn = got.get("ptp_sn")
    unit.combo_children_json = list(got.get("children") or [])
    unit.plan_source = "ptp"
    unit.plan_sync_time = got.get("sync_time")
    db.flush()
    print(f"[pw-qc] 单元 {unit.id} 的加工计划已补建,自动更正为 {unit.ptp_sn}")
    return True


def refresh_unknown_children(db: Session, unit, *, fetch=None) -> bool:
    """子件来源是 `unknown` 的,重查一次;查出来了就落库。返回是否改了。

    **为什么需要**:`unknown` 只有一个来源 —— `apply_child_sources` 反查采购单时
    源库不可达(`fetch_child_orders` 是三万多行的 UNION 查询,是全链最脆的一句)。
    那一刻建的单元会把清单**永久**冻在 unknown 上:`ensure_units` 见到点数行已挂
    单元就跳过,`refresh_missing_ptp` 只管 `missing_ptp` —— 于是重扫、重开都不会纠正,
    这一单直到做完都处在「判不了」的状态。

    与 `refresh_missing_ptp` 同一个套路:由 `unit_readiness` 在质检员打开这一单时
    触发,那正好是「现在到底能不能做」被关心的时刻,不用现场多做任何动作。

    ⚠️ **只补 unknown,不动已经定下来的**:`apply_child_sources` 本身是「只补不覆盖」,
       PTP 直挂的 order_sns 优先级最高。这里再加一道 —— 重查后仍有 unknown 就整个不落库,
       免得把「部分查到」写成一个半新半旧的清单。
    整段 fail-soft:源库还没好就保持原样,不抛。
    """
    if unit is None or unit.plan_source != "ptp":
        return False
    kids = list(unit.combo_children_json or [])
    if not any((c or {}).get("source") == "unknown" for c in kids):
        return False
    try:
        from .combo_source import apply_child_sources, fetch_child_orders

        fresh = apply_child_sources(kids, unit.plan_sn or "",
                                    fetch=fetch or fetch_child_orders)
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] 单元 {unit.id} 子件来源重查跳过(源库仍不可达): {exc}")
        return False
    if any((c or {}).get("source") == "unknown" for c in fresh):
        return False                                    
    unit.combo_children_json = fresh
    db.flush()
    print(f"[pw-qc] 单元 {unit.id} 的子件采购来源已重查补齐")
    return True


def _arrived_at(pkg, row) -> Optional[datetime]:
    """这个子件是**什么时候到的**。

    首选包裹的收货登记时刻;查不到包裹(PTP 漏挂采购单等)时退到点数行的建行时刻
    —— 那是「拉明细」发生的时间,一定晚于实际收货,所以是个**保守**的估计。
    两个都没有就返回 None,由调用方决定不落 children_ready_at ——
    **宁可空着,也不要用一个编出来的时刻去污染时长统计**。
    """
    if pkg is not None and getattr(pkg, "received_at", None):
        return pkg.received_at
    if row is not None and getattr(row, "created_at", None):
        return row.created_at
    return None


def _child_location(pkg, row, src: str = "purchased") -> str:
    """See the collaboration README for environment and data scope."""
    if row is not None and row.picked_at:
        who = row.picked_by_name or "?"
        return f"等货池（{who} {row.picked_at.strftime('%m-%d %H:%M')} 取的）"
    if pkg is not None:
        loc = getattr(pkg, "staging_location", None)
        return f"暂存位 {loc}" if loc else "已收货（未标暂存位）"
    if row is not None:
        return "已收货"          
    if src == "stock":
        return "库存件，不用等"
    if src == "unknown":
        return "采购来源没查到，不作等待判定"
    return "未收货"


def _inbound_logistics(order_sns, cache: Dict[str, Any]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import source as qc_source

    out: List[Dict[str, Any]] = []
    state = "none"
    for sn in order_sns:
        if sn not in cache:
            try:
                cache[sn] = qc_source.fetch_sibling_logistics(sn)
            except Exception as exc:                 
                cache[sn] = exc
        got = cache[sn]
        if isinstance(got, Exception):
            state = "unreachable" if state != "ok" else state
            continue
        for r in got:
            no = (r.get("logistics_no") or "").strip()
            if no and not any(x["logistics_no"] == no for x in out):
                out.append({"logistics_no": no,
                            "logistics_company": r.get("logistics_company") or ""})
    if out:
        state = "ok"
    return {"state": state, "items": out}


def unit_readiness(db: Session, unit_id: int, *, refresh: bool = True) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")

    
    refresh = refresh and unit.status != "已终止"
    refreshed = refresh_missing_ptp(db, unit) if refresh else False
    
    sources_refreshed = refresh_unknown_children(db, unit) if refresh else False

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .order_by(WarehouseQcItem.item_id)
        .all()
    )
    
    
    
    by_sku = {r.sku: r for r in rows}

    
    from .resupply_work import effective_children
    spec = effective_children(db, unit)
    if unit.kind == "single" and not spec:
        spec = [
            {"sku": r.sku, "product_name": r.product_name, "rate": 1,
             "order_sns": [r.order_sn] if r.order_sn else []}
            for r in rows
        ]

    children: List[Dict[str, Any]] = []
    _logi_cache: Dict[str, Any] = {}             
    judged: List[bool] = []
    arrivals: List[Optional[datetime]] = []      
    unknown_kids: List[str] = []                 

    for c in spec:
        sku = c.get("sku")
        order_sns = [s for s in (c.get("order_sns") or []) if s]
        rate = int(c.get("rate") or 1) or 1
        row = by_sku.get(sku)

        pkg = None
        scope_package_ids = {r.package_id for r in rows if r.sku == sku}
        for sn in order_sns:
            found = [p for p in _packages_by_order_sn(db, sn, sku=sku)
                     if p.id in scope_package_ids]
            if found:
                pkg = found[0]
                break

        
        
        
        
        
        
        
        
        
        
        
        
        
        src = c.get("source") or ("purchased" if order_sns else "stock")
        arrived: Optional[bool] = None
        if src == "unknown":
            unknown_kids.append(sku or "?")
        if src == "purchased":
            arrived = pkg is not None or row is not None or bool(c.get("qualified_source"))
            judged.append(bool(arrived))
            if arrived:
                if not c.get("qualified_source"):
                    arrivals.append(_arrived_at(pkg, row))

        
        
        inbound = ({"state": "none", "items": []} if arrived or src != "purchased"
                   else _inbound_logistics(order_sns, _logi_cache))

        children.append({
            
            
            "location": ("原合格余料" if c.get("qualified_source", {}).get("mode") == "qualified_unstocked"
                         else "领星库存（人工确认）" if c.get("qualified_source")
                         else _child_location(pkg, row, src)),
            "qualified_source": c.get("qualified_source"),
            
            
            "inbound_logistics": inbound["items"],
            "inbound_logistics_state": inbound["state"],
            "picked_by_name": row.picked_by_name if row is not None else None,
            "picked_at": (
                row.picked_at.isoformat()
                if row is not None and row.picked_at else None
            ),
            "sku": sku,
            "product_name": c.get("product_name") or (row.product_name if row else None),
            "rate": rate,
            "order_sns": order_sns,
            
            "source": src,
            "order_sns_from": c.get("order_sns_from") or "",
            "arrived": arrived,
            "received_by_name": getattr(pkg, "received_by_name", None),
            "received_at": (
                pkg.received_at.isoformat()
                if pkg is not None and pkg.received_at else None
            ),
            "staging_location": getattr(pkg, "staging_location", None),
            "logistics_no": getattr(pkg, "logistics_no", None),
            "qc_status": row.status if row is not None else None,
            "qc_user_name": row.qc_user_name if row is not None else None,
            "qc_at": row.qc_at.isoformat() if row is not None and row.qc_at else None,
            "quantity_expected": row.quantity_expected if row is not None else None,
            "quantity_actual": row.quantity_actual if row is not None else None,
            
            
            "qc_item_id": row.id if row is not None else None,
            "precheck_at": (
                row.precheck_at.isoformat()
                if row is not None and row.precheck_at else None
            ),
            "precheck_by_name": row.precheck_by_name if row is not None else None,
            "exception_id": row.exception_id if row is not None else None,
        })

    if unit.kind == "single":
        ready: Optional[bool] = True
    elif unit.plan_source != "ptp":
        
        ready = None
    elif unknown_kids:
        
        
        
        
        
        
        ready = None
    else:
        
        
        ready = all(judged)

    
    
    
    
    
    if ready is not True and unit.status not in ("已终止", "质检完成"):
        unit.children_ready_at = None
    if (unit.status != "已终止" and ready and unit.children_ready_at is None
            and arrivals and all(arrivals)):
        unit.children_ready_at = max(arrivals)
        db.flush()

    
    
    
    sets = sets_available(rows, spec)
    
    
    
    
    expected = sets_expected(rows, spec, kind=unit.kind, plan_sn=unit.plan_sn)
    exc_qty = _reported_exception_qty(db, unit.id)

    return {
        "unit_id": unit.id,
        **arrival_scope.info(db, unit, rows),
        "kind": unit.kind,
        "target_sku": unit.target_sku,
        
        
        
        "wid": unit.wid,
        "warehouse_name": unit.warehouse_name,
        "warehouse_mixed": unit.warehouse_mixed,
        "plan_creator": unit.plan_creator,
        "plan_purchaser": unit.plan_purchaser,
        "plan_source": unit.plan_source,
        "ptp_sn": unit.ptp_sn,
        
        "plan_sync_time": (
            unit.plan_sync_time.isoformat() if unit.plan_sync_time else None
        ),
        "note": unit_note(unit),
        
        "ptp_urged_at": (
            unit.ptp_urged_at.isoformat() if unit.ptp_urged_at else None
        ),
        "ptp_urged_by_name": unit.ptp_urged_by_name,
        
        
        
        "plan_sn": unit.plan_sn,
        
        "ptp_just_found": refreshed,
        "sources_just_found": sources_refreshed,
        
        
        "unknown_children": unknown_kids,
        "ready": ready,
        
        "children_ready_at": (
            unit.children_ready_at.isoformat() if unit.children_ready_at else None
        ),
        "qc_started_at": (
            unit.qc_started_at.isoformat() if unit.qc_started_at else None
        ),
        "qc_started_by_name": unit.qc_started_by_name,
        "sets_available": sets,
        
        
        "sets_expected": expected,
        "exception_qty": exc_qty,
        "children": children,
    }


def sibling_packages(
    db: Session,
    order_sn: Optional[str],
    *,
    exclude_logistics_no: Optional[str] = None,
    sibling_lookup: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """同一 PO 下的其他包裹 —— 设计 §3.1.1 的两条提示。

    提示 1:这单还有别的包裹(收没收货、放在哪)
    提示 2:已经有人在质检这单了(谁、什么状态)

    目的是让同一个 PO 的包裹尽量由一个人做完。
    ⚠️ **只提示,不加锁** —— 别人在弄不阻止你接着弄,只是让你知道。
    """
    from purchase_warehouse.receiving.models import WarehousePackage

    sn = (order_sn or "").strip()
    if not sn:
        return {"order_sn": "", "packages": [], "has_qc_started": False,
                "source_unreachable": False}

    try:
        siblings = (sibling_lookup or qc_source.fetch_sibling_logistics)(sn)
    except Exception as exc:  # noqa: BLE001
        
        print(f"[pw-qc] 兄弟包裹提示跳过(不影响质检): {exc}")
        return {"order_sn": sn, "packages": [], "has_qc_started": False,
                "source_unreachable": True}

    me = (exclude_logistics_no or "").strip()
    nos = [s.get("logistics_no") for s in siblings if s.get("logistics_no") != me]
    if not nos:
        return {"order_sn": sn, "packages": [], "has_qc_started": False,
                "source_unreachable": False}

    received = [p for p in packages_for_logistics_numbers(db, nos) if p.logistics_no != me]
    qc_by_pkg: Dict[int, WarehouseQcItem] = {}
    if received:
        for row in (
            db.query(WarehouseQcItem)
            .filter(WarehouseQcItem.package_id.in_([p.id for p in received]))
            .all()
        ):
            
            qc_by_pkg.setdefault(row.package_id, row)

    out: List[Dict[str, Any]] = []
    started = False
    seen = set()
    for s in siblings:
        no = s.get("logistics_no")
        if not no or no == me:
            continue
        matches = [p for p in received if no in package_lookup_numbers(p)]
        for pkg in matches or [None]:
            identity = ("package", pkg.id) if pkg else ("unreceived", no)
            if identity in seen:
                continue
            seen.add(identity)
            qc = qc_by_pkg.get(pkg.id) if pkg else None
            if qc is not None:
                started = True
            out.append({
                "logistics_no": pkg.logistics_no if pkg else no,
                "parent_logistics_no": next(iter(package_lookup_numbers(pkg)[1:]), None) if pkg else None,
                "logistics_company": s.get("logistics_company"),
                "received": pkg is not None,
                "staging_location": pkg.staging_location if pkg else None,
                "qc_status": qc.status if qc else None,
                "qc_user_name": qc.qc_user_name if qc else None,
            })

    return {
        "order_sn": sn,
        "packages": out,
        "has_qc_started": started,
        "source_unreachable": False,
    }


def _item_brief(row, unit_status: Optional[str] = None,
               unit_board_no: Optional[str] = None,
               unit_kind: Optional[str] = None,
               unit_target_sku: Optional[str] = None) -> Dict[str, Any]:
    """**质检行对外的唯一权威形状** —— 列表、提交响应、面单打印共用这一份。

    别在多处各拼一份:Decimal / datetime 的转换漏一处,前端就拿到 JSON 序列化错误。
    """

    def _f(v):
        return float(v) if v is not None else None

    return {
        "id": row.id,
        "package_id": row.package_id,
        "logistics_no": row.logistics_no,
        "order_sn": row.order_sn,
        "item_id": row.item_id,
        "sku": row.sku,
        "product_name": row.product_name,
        "supplier_name": row.supplier_name,
        
        "supplier_id": row.supplier_id,
        "quantity_expected": row.quantity_expected,
        "quantity_actual": row.quantity_actual,
        "quantity_segment": row.quantity_segment,
        "arrival_fact_id": row.arrival_fact_id,
        "status": row.status,
        
        
        "unit_id": row.unit_id,
        
        
        
        "unit_target_sku": unit_target_sku,
        
        
        
        
        "unit_status": unit_status,
        
        
        "unit_kind": unit_kind,
        
        
        
        "board_no": unit_board_no,
        "plan_sn": row.plan_sn,
        
        
        "picked_by_name": row.picked_by_name,
        "picked_at": row.picked_at.isoformat() if row.picked_at else None,
        
        "precheck_at": row.precheck_at.isoformat() if row.precheck_at else None,
        "precheck_by_name": row.precheck_by_name,
        "qc_user_id": row.qc_user_id,
        "qc_user_name": row.qc_user_name,
        "qc_at": row.qc_at.isoformat() if row.qc_at else None,
        "exception_choice": row.exception_choice,      
        "exception_id": row.exception_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_items(
    db: Session,
    package_id: Optional[int] = None,
    board_no: Optional[str] = None,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """列表。三个过滤器都可空 —— 都空时返回全部(现场量不大,不做分页)。

    排序按 id 升序,与拉快照的顺序一致,质检员从上往下做。
    """
    q = db.query(WarehouseQcItem)
    if package_id:
        q = q.filter(WarehouseQcItem.package_id == package_id)
    if board_no:
        from .models import WarehouseQcUnit
        q = q.filter(
            WarehouseQcItem.unit_id.in_(
                db.query(WarehouseQcUnit.id).filter(
                    WarehouseQcUnit.board_no == board_no)
            )
        )
    if status:
        q = q.filter(WarehouseQcItem.status == status)
    rows = q.order_by(WarehouseQcItem.id).all()

    progress = _progress_map(db, rows)
    umap = _unit_map(db, rows)
    out = []
    for r in rows:
        st, bno, kind, tsku = umap.get(r.unit_id, (None, None, None, None))
        brief = _item_brief(r, unit_status=st, unit_board_no=bno, unit_kind=kind,
                            unit_target_sku=tsku)
        brief["progress"] = progress.get((r.order_sn, r.item_id))
        out.append(brief)
    return out


def _unit_map(db: Session, rows) -> Dict[int, tuple]:
    """unit_id → (状态, 板号, kind, 交付 SKU)。一次 IN 查询,不是 N+1。

    带 kind 是为了让扫码页的按钮文案分流(取件后能不能马上做),
    **不查到齐情况** —— 那要按子件逐个回查包裹,扫一次包裹要跑 N 遍,不值。
    到齐与否在打开具体 SKU 时由 unit_readiness 给。
    """
    from .models import WarehouseQcUnit

    ids = {r.unit_id for r in rows if r.unit_id}
    if not ids:
        return {}
    return {
        uid: (st, bno, kind, tsku) for uid, st, bno, kind, tsku in
        db.query(WarehouseQcUnit.id, WarehouseQcUnit.status,
                 WarehouseQcUnit.board_no, WarehouseQcUnit.kind,
                 WarehouseQcUnit.target_sku)
        .filter(WarehouseQcUnit.id.in_(ids)).all()
    }


def _progress_map(db: Session, rows) -> Dict[Any, Dict[str, Any]]:
    """(order_sn, item_id) → 该 PO 该 SKU **跨所有包裹**的累计已质检数。

    这是设计 A12 要展示的事实:一个采购单可能分多箱发,ERP 拆不出哪个 SKU 在哪个箱,
    所以「本箱实收」跟「整单应到」本来就不该相等。给累计数让质检员自己判断,
    **不拿它自动报异常**。

    一次分组查询,不是 N+1。
    """
    keys = {(r.order_sn, r.item_id) for r in rows if r.order_sn and r.item_id}
    if not keys:
        return {}

    item_ids = {k[1] for k in keys}
    agg = (
        db.query(
            WarehouseQcItem.order_sn,
            WarehouseQcItem.item_id,
            func.sum(WarehouseQcItem.quantity_actual),
            func.max(WarehouseQcItem.quantity_expected),
        )
        .filter(WarehouseQcItem.item_id.in_(item_ids))
        .group_by(WarehouseQcItem.order_sn, WarehouseQcItem.item_id)
        .all()
    )
    out: Dict[Any, Dict[str, Any]] = {}
    for order_sn, item_id, done, expected in agg:
        if (order_sn, item_id) not in keys:
            continue
        done = int(done or 0)          
        expected = int(expected or 0)
        out[(order_sn, item_id)] = {
            "done": done,
            "expected": expected,
            "short": expected - done,   
        }
    return out
















_ITEM_EDITABLE_NUM = ("quantity_actual",)



_UNIT_EDITABLE_NUM = ("package_material_qty",)
_UNIT_EDITABLE_STR = ("package_material", "package_method", "package_spec",
                      "assembly_note", "grade")
_UNIT_EDITABLE_DEC = ("length_cm", "width_cm", "height_cm", "weight_g")



_UNIT_EDITABLE_JSON = ("package_materials_json", "special_packings_json",
                       "special_cases_json")


_PACK_LIST_MAX = 20


def normalize_pack_materials(raw) -> list:
    """把前端传来的包材多选归一成 [{"category","name","qty"}]。

    没名字的行直接丢 —— 现场加了一行又没选包材时不该在纸上留一个空条目。
    用量允许为空(有些包材论「用不用」不论「用几个」),但**不补 0**:
    0 会被组装工读成「不用这个包材」,而那是另一回事。
    """
    out, seen = [], set()
    for row in (raw or [])[:_PACK_LIST_MAX]:
        if isinstance(row, str):
            row = {"name": row}
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        qty = row.get("qty")
        if qty in (None, ""):
            qty = None
        else:
            try:
                qty = int(qty)
            except (TypeError, ValueError):
                qty = None
            if qty is not None and qty < 0:
                qty = None
        cat = str(row.get("category") or "").strip() or None
        out.append({"category": cat, "name": name[:255], "qty": qty})
    return out


def normalize_pack_names(raw) -> list:
    """特殊包装 / 特殊情况:一串名字,去空去重保序。"""
    out, seen = [], set()
    for item in (raw or [])[:_PACK_LIST_MAX]:
        if isinstance(item, dict):
            item = item.get("name")
        name = str(item or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name[:255])
    return out


def _who(user) -> tuple:
    return (
        getattr(user, "id", None),
        getattr(user, "full_name", None) or getattr(user, "username", None),
    )


def review_names(user) -> set:
    """一个门户用户在新品确认里**用来认领的名字**:full_name / username(去空白、去空)。

    ERP / 领星里的人名是姓名字串,门户侧按这两个字段精确匹配,不做前缀 / 模糊。
    """
    if user is None:
        return set()
    mine = {(getattr(user, "full_name", None) or "").strip(),
            (getattr(user, "username", None) or "").strip()}
    mine.discard("")
    return mine


def review_owner_names(unit) -> List[str]:
    """See the collaboration README for environment and data scope."""
    out: List[str] = []
    for n in (getattr(unit, "product_developer", None), getattr(unit, "plan_creator", None)):
        n = (n or "").strip()
        if n and n not in out:
            out.append(n)
    return out


def _active_portal_users(db: Session, names) -> list:
    """姓名 → 对得上的**在职**门户账号 [(id, full_name, username)](full_name / username 精确匹配)。

    🔴 停用的账号算「找不到」:人走了卡片还发给他,等于没发 —— 兜底链(开发人 / 发起人 →
       采购员)要的就是「真能收到的人」。只查列不查实体(User.departments 是急加载关系)。
    库里那一侧也去首尾空白再比:手工建的账号 full_name 可能带尾随空格(同步来的会去掉),
    不去的话发起人自己收不到卡,判据那边却认他 —— 收件人和负责人就分叉了。
    """
    uniq = sorted({(str(n) or "").strip() for n in names if n} - {""})
    if not uniq:
        return []
    from auth.models import User

    return (db.query(User.id, User.full_name, User.username)
            .filter(User.is_active.is_(True))
            .filter(func.trim(User.full_name).in_(uniq) | func.trim(User.username).in_(uniq))
            .order_by(User.id).all())


def _active_user_ids(db: Session, names) -> List[int]:
    return [r[0] for r in _active_portal_users(db, names)]


def active_owner_names(db: Session, names) -> set:
    """`names` 里对得上在职门户账号的那几个名字 —— **一次查完**。

    列表 / 红点 / 已处理要判「采购员兜底」(开发人和发起人是不是都找不到),粗筛出来可能
    有几十单都挂在同一个采购员名下;逐单查库的话,红点每 30 秒一轮就是几十条 SQL。
    """
    wanted = {(str(n) or "").strip() for n in names if n} - {""}
    hit = set()
    for _uid, full_name, username in _active_portal_users(db, wanted):
        for v in ((full_name or "").strip(), (username or "").strip()):
            if v in wanted:
                hit.add(v)
    return hit


def review_recipient_ids(db: Session, unit) -> List[int]:
    """See the collaboration README for environment and data scope."""
    ids = _active_user_ids(db, review_owner_names(unit))
    if ids:
        return ids
    return _active_user_ids(db, [getattr(unit, "plan_purchaser", None)])


def owns_review(db: Session, names: set, *, developer, creator, purchaser,
                active: Optional[set] = None) -> bool:
    """名字集合 `names`(一个门户用户的 review_names)是不是这一单新品确认的负责人。

    与 review_recipient_ids **同一条链** —— 谁收到了卡,谁就能在列表里看到、能点:
      · 开发人或 PP 发起人对得上 → 是;
      · 采购员对得上,且开发人和发起人**都**找不到在职账号(卡片兜底发给了采购员)→ 是;
      · 其它 → 否。

    参数拆成三个名字而不是传单元:「已处理」页签用的是事件表上的发起人快照 + 单元上的开发人。
    `active`:批量判时由调用方先用 active_owner_names 一次查好的在职名字;不给就现查。
    """
    if not names:
        return False
    primary = [n for n in ((developer or "").strip(), (creator or "").strip()) if n]
    if names & set(primary):
        return True
    buyer = (purchaser or "").strip()
    if not (buyer and buyer in names):
        return False
    found = active if active is not None else active_owner_names(db, primary)
    return not (set(primary) & found)


def unit_belongs_to(db: Session, unit, user) -> bool:
    """See the collaboration README for environment and data scope."""
    return owns_review(db, review_names(user),
                       developer=getattr(unit, "product_developer", None),
                       creator=getattr(unit, "plan_creator", None),
                       purchaser=getattr(unit, "plan_purchaser", None))


def can_review(db: Session, unit, user) -> bool:
    """See the collaboration README for environment and data scope."""
    from auth.utils import is_admin

    return is_admin(user) or unit_belongs_to(db, unit, user)


def capture_product_developer(unit, *, fetch=None) -> None:
    """See the collaboration README for environment and data scope."""
    if fetch is None:
        
        
        
        from .combo_source import fetch_product_developer as fetch
    try:
        got = fetch(unit.target_sku)
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.developer_lookup_failed unit=%s sku=%s: %s",
                       getattr(unit, "id", None), getattr(unit, "target_sku", None), exc)
        return
    if got:
        unit.product_developer = got


def _record_review_event(db: Session, unit, *, action: str, user, via: str, at,
                         reason: Optional[str] = None,
                         offline_by: Optional[str] = None,
                         offline_note: Optional[str] = None,
                         sibling_of: Optional[int] = None) -> bool:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcReviewEvent

    uid, uname = _who(user)
    try:
        with db.begin_nested():
            db.add(WarehouseQcReviewEvent(
                unit_id=unit.id,
                target_sku=unit.target_sku,
                target_product_name=unit.target_product_name,
                plan_sn=unit.plan_sn,
                plan_creator=unit.plan_creator,
                action=action,
                via=via or "web",
                actor_user_id=uid,
                actor_name=uname,
                reason=reason,
                offline_by_name=offline_by,
                offline_note=offline_note,
                sibling_of_unit_id=sibling_of,
                created_at=at or datetime.now(),
            ))
            db.flush()
        return True
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.event.write_failed unit=%s action=%s: %s",
                       getattr(unit, "id", None), action, exc)
        return False

















_VOID_ACTIONS = ("withdraw", "reopen", "pause")

_CONFIRM_ACTIONS = ("approve", "offline_confirm", "reopen")

STALE_REVIEW_MSG = "资料已更新，请刷新后重新确认"


def review_round(unit) -> Optional[str]:
    """本轮送审的轮次标记(= 本轮提交时刻 qc_at)。没在送审中(撤回 / 重新确认后)为 None。

    🔴 卡片按钮、网页请求、落定前的比对**只许用这一个函数**算 —— 两处各算一遍,
       时间格式差一点(带不带微秒)就会把每一张正常的卡片都判成「已失效」。
    """
    at = getattr(unit, "qc_at", None)
    return at.isoformat() if at else None


def _latest_review_event(db: Session, unit_id, actions):
    """这个单元在 `actions` 里最近的一条确认记录,没有则 None。

    fail-soft + SAVEPOINT:表没建 / 查挂了按「没有」算(PG 一条语句失败会废掉整个事务,
    而这里常在提交 / 落定的事务里被调)。
    """
    from .models import WarehouseQcReviewEvent

    if not unit_id:
        return None
    try:
        with db.begin_nested():
            return (db.query(WarehouseQcReviewEvent)
                    .filter(WarehouseQcReviewEvent.unit_id == unit_id,
                            WarehouseQcReviewEvent.action.in_(actions))
                    .order_by(WarehouseQcReviewEvent.id.desc())
                    .first())
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.event.read_failed unit=%s: %s", unit_id, exc)
        return None


def review_round_is_current(db: Session, unit, token: Optional[str]) -> bool:
    """这张卡片 / 这个网页带来的轮次,是不是**当前这一轮**。

    带了轮次:必须与 review_round(unit) 一致。
    没带(上线前发出去的旧卡片、没刷新的旧网页):只有这一单**从没撤回 / 重新确认过**
    才认 —— 撤回过的话,旧卡片上那份数据可能早就被改掉了。
    """
    if token:
        return token == review_round(unit)
    return _latest_review_event(db, getattr(unit, "id", None), _VOID_ACTIONS) is None


def reconfirm_note(db: Session, unit) -> Optional[str]:
    """正处在「修改后待重新确认」(拍板 40)→ 上次确认的值(「上次确认：…」);否则 None。

    判据:approve / offline_confirm / reopen 三种事件里最近的一条是 reopen。
    驳回、撤回不打断它 —— 重新确认中被驳回、改完再交,仍然是「上次确认过另一套值」。
    """
    ev = _latest_review_event(db, getattr(unit, "id", None), _CONFIRM_ACTIONS)
    if ev is None or ev.action != "reopen":
        return None
    return ev.reason or "上次确认：-"


def reconfirm_notes(db: Session, unit_ids) -> Dict[int, str]:
    """reconfirm_note 的批量版(运营待确认列表一次拿全,不逐条查)。fail-soft。"""
    from .models import WarehouseQcReviewEvent

    ids = [i for i in (unit_ids or []) if i]
    if not ids:
        return {}
    latest: Dict[int, Tuple[str, Optional[str]]] = {}
    try:
        with db.begin_nested():
            for uid, action, reason in (
                    db.query(WarehouseQcReviewEvent.unit_id, WarehouseQcReviewEvent.action,
                             WarehouseQcReviewEvent.reason)
                    .filter(WarehouseQcReviewEvent.unit_id.in_(ids),
                            WarehouseQcReviewEvent.action.in_(_CONFIRM_ACTIONS))
                    .order_by(WarehouseQcReviewEvent.id)
                    .all()):
                latest[uid] = (action, reason)
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.event.read_failed units=%s: %s", ids[:5], exc)
        return {}
    return {uid: (reason or "上次确认：-")
            for uid, (action, reason) in latest.items() if action == "reopen"}


def _lock_unit(db: Session, unit_id):
    """取单元并**锁行**(PG `SELECT … FOR UPDATE`)。

    撤回、重新确认、运营通过 / 驳回、已和运营确认四条路都改同一行的 status:
    不锁的话「撤回」与「通过」交错,谁后写谁赢 —— 运营以为批了,质检以为撤了。
    `populate_existing`:会话里若已有这一行(router 先 get 过),用锁到的最新值盖掉旧值。
    SQLite 不支持 FOR UPDATE(测试环境单线程),照 exception_center 的做法降级成普通读。
    """
    from .models import WarehouseQcUnit

    q = db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id == unit_id)
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        
        with db.no_autoflush:
            identity = (db.query(WarehouseQcUnit.plan_sn, WarehouseQcUnit.target_sku)
                        .filter(WarehouseQcUnit.id == unit_id).one_or_none())
        if identity is not None:
            procurement.lock_round(db, identity[0], identity[1])
        db.flush()
        q = q.with_for_update().populate_existing()
    return q.one_or_none()


def _num_text(v) -> str:
    if v is None:
        return "-"
    return format(Decimal(str(v)).normalize(), "f")


def _assert_not_terminated(unit) -> None:
    if unit is not None and unit.status == "已终止":
        raise ValueError("本次质检已终止，已转异常处理，不可继续操作")


def _lock_item_for_edit(db: Session, qc_item_id: int):
    """与结束/复核共用单元锁，避免旧页面保存把终态覆盖回质检中。"""
    row = db.get(WarehouseQcItem, qc_item_id)
    if row is None:
        raise ValueError("质检记录不存在")
    if row.unit_id:
        _assert_not_terminated(_lock_unit(db, row.unit_id))
    row = (db.query(WarehouseQcItem).filter_by(id=qc_item_id)
           .populate_existing().one())
    _assert_not_terminated(row)
    return row


def _spec_text(unit) -> str:
    """尺寸毛重的一行书面写法:「25×20×1.5 cm / 125 g」(缺的写 -)。"""
    dims = (unit.length_cm, unit.width_cm, unit.height_cm)
    d = ("×".join(_num_text(x) for x in dims) + " cm"
         if all(x is not None for x in dims) else "-")
    w = f"{_num_text(unit.weight_g)} g" if unit.weight_g is not None else "-"
    return f"{d} / {w}"


def _sent_card_ids(unit) -> List[str]:
    """这一单已发出的确认卡片的消息 id —— **在事务里先抄下来**,提交之后再去改卡。

    不能留到后台任务里再读 review_card_json:撤回后马上重新提交的话,新一轮发卡会先把它
    覆盖掉,后台任务就会去改**新**卡片(把刚发出去的那张改成「已撤回」)。
    """
    blob = unit.review_card_json if isinstance(unit.review_card_json, dict) else {}
    return [s["message_id"] for s in (blob.get("sent") or [])
            if isinstance(s, dict) and s.get("message_id")]


def save_item(db: Session, qc_item_id: int, payload: Dict[str, Any], user) -> Dict[str, Any]:
    """暂存**点数** —— 这一行只管实收数量。

    规格(尺寸/重量/包材/打包/样品照/等级)走 `save_unit`,不在这里 ——
    它们属于交付 SKU,不属于任何一个子件(设计 §3.2)。

    状态:待质检 → 质检中。已完成的行仍可改,但不倒退状态、不动 qc_at。
    """
    from .models import WarehouseQcUnit

    row = _lock_item_for_edit(db, qc_item_id)
    if row.unit_id:
        from .quantity_operations import assert_active_work
        assert_active_work(db, row.unit_id)
    if row.status == "挂起":
        raise ValueError("该行已挂起,请先恢复再录入")
    if row.unit_id and db.get(WarehouseQcUnit, row.unit_id).status == "待运营确认":
        raise ValueError("已提交运营确认，资料已锁定。如需修改，请先撤回提交。")
    arrival_scope.start(db, row, payload.get("scope_item_ids"))

    for key in _ITEM_EDITABLE_NUM:
        if key in payload:
            v = payload[key]
            setattr(row, key, None if v is None or v == "" else int(v))

    row.qc_user_id, row.qc_user_name = _who(user)
    if row.unit_id:
        
        _stamp_start(db.get(WarehouseQcUnit, row.unit_id), user)
    if row.status == "待质检":
        row.status = "质检中"
    db.flush()
    sync_package_status(db, row.package_id)
    return _item_brief(row)


def apply_sets(db: Session, unit_id: int, sets: int, user=None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    _assert_not_terminated(unit)
    if unit.kind != "combo":
        raise ValueError("独立品直接填实收件数,不走套数")
    n = int(sets)
    if n < 0:
        raise ValueError("套数不能是负数")

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit_id)
        .order_by(WarehouseQcItem.id)
        .all()
    )
    by_sku: Dict[str, List[WarehouseQcItem]] = {}
    for r in rows:
        by_sku.setdefault((r.sku or "").strip(), []).append(r)

    filled, skipped = [], []
    for c in (unit.combo_children_json or []):
        sku = (c.get("sku") or "").strip()
        if not sku:
            continue
        src = c.get("source") or ("purchased" if c.get("order_sns") else "stock")
        if src != "purchased":
            
            skipped.append({"sku": sku, "why": "stock" if src == "stock" else "unknown_source"})
            continue
        rate = int(c.get("rate") or 1) or 1
        got = by_sku.get(sku) or []
        if not got:
            skipped.append({"sku": sku, "why": "not_arrived"})
            continue
        if len(got) > 1:
            skipped.append({"sku": sku, "why": "split_shipment"})
            continue
        got[0].quantity_actual = n * rate
        filled.append({"sku": sku, "rate": rate, "quantity_actual": n * rate,
                       "item_id": got[0].id})

    
    _stamp_start(unit, user)
    db.flush()
    return {
        "sets": n,
        "filled": filled,
        "skipped": skipped,
        "items": [_item_brief(r) for r in rows],
    }


def sets_available(rows, children=None) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    if not rows:
        return None
    rate_of = {
        (c.get("sku") or "").strip(): (int(c.get("rate") or 1) or 1)
        for c in (children or []) if c.get("sku")
    }
    got: Dict[str, Optional[int]] = {}
    for c in children or []:
        if c.get("qualified_source"):
            got[(c.get("sku") or "").strip()] = c["qualified_source"].get("quantity")
    for r in rows:
        sku = (r.sku or "").strip()
        if r.quantity_actual is None:
            got[sku] = None                     
        elif got.get(sku, 0) is not None:
            got[sku] = (got.get(sku) or 0) + int(r.quantity_actual)

    
    
    
    
    
    for c in (children or []):
        sku = (c.get("sku") or "").strip()
        src = c.get("source") or ("purchased" if c.get("order_sns") else "stock")
        if src == "purchased" and got.get(sku) is None:
            return None
        
        
        
        
        if src == "unknown":
            return None

    if not got or any(v is None for v in got.values()):
        return None
    
    
    
    
    
    
    return min(
        (
            (v // rate_of.get(k, 1)) for k, v in got.items()
            
            
            if not rate_of or k in rate_of
        ),
        default=None,
    )


def _combo_sets_expected(plan_sn, fetch_plan=None) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    fetch = fetch_plan
    if fetch is None:
        from .combo_source import fetch_plan as _fetch      

        fetch = _fetch
    try:
        plan = fetch((plan_sn or "").strip())
    except Exception as exc:                                # noqa: BLE001
        logger.warning("[pw-qc] 采购应到套数查不成(PP=%s): %s", plan_sn, exc)
        return None
    if not plan:
        return None                                         
    n = plan.get("quantity_plan")
    if n is None:
        return None                                         
    try:
        return int(n)
    except (TypeError, ValueError):
        return None


def sets_expected(rows, children=None, *, kind=None, plan_sn=None,
                  fetch_plan=None) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    
    
    
    
    if (kind or "") == "combo":
        return _combo_sets_expected(plan_sn, fetch_plan)

    if not rows:
        return None
    rate_of = {
        (c.get("sku") or "").strip(): (int(c.get("rate") or 1) or 1)
        for c in (children or []) if c.get("sku")
    }
    
    got: Dict[str, int] = {}
    purchase_rows = {}
    for index, r in enumerate(rows):
        order_sn, item_id = getattr(r, "order_sn", None), getattr(r, "item_id", None)
        key = (order_sn, item_id) if order_sn and item_id is not None else ("row", index)
        current = purchase_rows.get(key)
        if current is None or int(r.quantity_expected or 0) > int(current.quantity_expected or 0):
            purchase_rows[key] = r
    for r in purchase_rows.values():
        sku = (r.sku or "").strip()
        got[sku] = got.get(sku, 0) + int(r.quantity_expected or 0)

    for c in (children or []):
        sku = (c.get("sku") or "").strip()
        src = c.get("source") or ("purchased" if c.get("order_sns") else "stock")
        if src == "purchased" and sku not in got:
            return None
        if src == "unknown":
            return None

    if not got:
        return None
    return min(
        (
            (v // rate_of.get(k, 1)) for k, v in got.items()
            if not rate_of or k in rate_of
        ),
        default=None,
    )


def _reported_exception_qty(db: Session, unit_id) -> Optional[int]:
    """这个单元**已经报掉**多少件 —— 录入屏参考数条第二格。

    链路:`unit.id` → `warehouse_qc_items.id` → `warehouse_exceptions.source_ref`
    (`source_type='qc'`)→ Σ `quantity_exception`。

    ⚠️ 取的是「**报了多少**」(`quantity_exception`),不是入库那边取的
       「**处理了多少**」(`resolutions.quantity`,inbound/service.py 的
       `_exception_deduction`)。两处口径不同是有意的:质检员刚报完、运营还没
       给结论时,录入屏就该把它从参考数里减掉;而入库要的是已经有结论的那部分。

    🔴 **三态**:0 → 0(查过了,这单没报过异常);N → N;**查不成 → None**
       (界面写「没查成」,不写 0,而且这时候第三格不算)。把两者都显示成 0 的话,
       现场会照着一个凭空高出来的可入库数去建单。

    异常台是**别人的表**,跨模块只读一律包 SAVEPOINT —— PG 上裸 try/except
    会把整个外层事务打成 aborted,连带把 readiness 整个请求打死。
    """
    try:
        with db.begin_nested():
            from purchase_warehouse.exception_center.resolution_scope import reported_quantity
            scoped, value = reported_quantity(db, unit_id)
            if scoped:
                return value
            from purchase_warehouse.exception_center.models import WarehouseException

            total = (
                db.query(func.sum(WarehouseException.quantity_exception))
                .join(
                    WarehouseQcItem,
                    WarehouseException.source_ref == WarehouseQcItem.id,
                )
                .filter(
                    WarehouseException.source_type == "qc",
                    WarehouseQcItem.unit_id == int(unit_id or 0),
                )
                .scalar()
            )
            return int(total or 0)
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 查已报异常件数跳过(参考数条降级): {exc}")
        return None













_SPEC_FIELDS = ("package_material", "package_material_qty", "package_method",
                "package_spec", "assembly_note",
                "package_materials_json", "special_packings_json", "special_cases_json")


def _spec_blank(v) -> bool:
    """这一栏算不算「没填」。

    🔴 空列表要算「没填」。多选版存的是 list,而 `[] not in (None, "")` 是 True ——
       不单独判的话,「这次一个都没选」会被当成有效值写进 SKU 表,
       把上一次选好的包材整组抹掉。只覆盖非空值这条规矩对 list 同样要成立。
    """
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, (list, tuple, dict)):
        return len(v) == 0
    return False










HISTORY_MAX = 200
HISTORY_DEFAULT_DAYS = 7


def _unit_ids_by_board_history(db: Session, board_no: str) -> List[int]:
    """按板号找单元 —— 拿**入库记录里的不可变快照**(049 的 v064)。

    `units.board_no` 在板腾空时会被置空,所以已入库的单元只看它搜不到。
    跨模块读,包 SAVEPOINT + fail-soft:搜不成就当这一路没命中,
    不能让整个历史页挂掉。
    """
    bn = (board_no or "").strip()
    if not bn:
        return []
    try:
        with db.begin_nested():
            from purchase_warehouse.inbound.models import WarehouseInboundRecord

            return [r[0] for r in
                    db.query(WarehouseInboundRecord.unit_id)
                    .filter(WarehouseInboundRecord.board_no == bn)
                    .distinct().all() if r[0]]
    except Exception as exc:                            # noqa: BLE001
        logger.warning("qc.history.board_history_failed board=%r: %s", bn, exc)
        return []


def history(db: Session, *, uid: Optional[int] = None, q: str = "",
            days: int = HISTORY_DEFAULT_DAYS,
            limit: int = 60) -> Dict[str, Any]:
    """手机历史屏。`uid` 非空 = 只看这个人参与过的;None = 全员。

    🔴 **「我做过的」认三个字段**:开工人 / 提交人 / 最后动过的人。
       常见的是 A 点完数下班、B 第二天提交 —— 只认一个字段会让其中一个人
       在自己的历史里找不到他真的做过的单。

    两种用法 —— **放开的是「搜」,不是「列」**(计划 §六):
      - **不输关键字**:只列**已完成**(`qc_at` 非空)、近 `days` 天、按完成时间倒序,
        与批次 H 之前一致(有测试钉着)。在做的、等确认的都在台面上,再列一遍会混。
      - **输了关键字**(拍板 13「搜索改全量」):不看 `qc_at`、忽略 `days` ——
        在做的 / 等确认的 / 已完成的单元,加上**预检过的子件**一件一行
        (按 SKU / 快递单 / 采购单匹配;`uid` 非空时只认**本人预检的**)。
        人来搜一个具体的 SKU / 快递单,就是因为记不清哪天做的、做到哪一步了。

    每行带 `row_type`("unit" / "kid")与 `status_label`。🔴 状态词由电脑版质检记录
    **同一个函数**给(record_status_label / kid_record_label)—— 手机和电脑不许各说各的。
    """
    from .models import WarehouseQcItem, WarehouseQcUnit

    qq = (q or "").strip()
    rows = db.query(WarehouseQcUnit)
    history_at = case(
        (WarehouseQcUnit.status == "已终止", WarehouseQcUnit.updated_at),
        else_=func.coalesce(WarehouseQcUnit.qc_at, WarehouseQcUnit.qc_started_at,
                           WarehouseQcUnit.created_at),
    )
    if not qq:
        rows = rows.filter(or_(WarehouseQcUnit.qc_at.isnot(None),
                               WarehouseQcUnit.status == "已终止"))

    if uid:
        rows = rows.filter(or_(WarehouseQcUnit.qc_user_id == uid,
                               WarehouseQcUnit.submitted_by_id == uid,
                               WarehouseQcUnit.qc_started_by == uid))
    n = max(1, min(int(limit or 60), HISTORY_MAX))
    kids: List[Any] = []
    if qq:
        
        
        sub = (
            db.query(WarehouseQcItem.unit_id)
            .filter(or_(WarehouseQcItem.sku.ilike(f"%{qq}%"),
                        WarehouseQcItem.logistics_no.ilike(f"%{qq}%"),
                        WarehouseQcItem.order_sn.ilike(f"%{qq}%")))
        )
        
        
        
        by_board = _unit_ids_by_board_history(db, qq)
        rows = rows.filter(or_(WarehouseQcUnit.target_sku.ilike(f"%{qq}%"),
                               WarehouseQcUnit.board_no.ilike(f"%{qq}%"),
                               WarehouseQcUnit.plan_sn.ilike(f"%{qq}%"),
                               WarehouseQcUnit.id.in_(sub),
                               WarehouseQcUnit.id.in_(by_board)))
        
        at = history_at
        got = (rows.order_by(at.desc(), WarehouseQcUnit.id.desc())
               .limit(n + 1).all())
        
        
        kq = (db.query(WarehouseQcItem)
              .filter(WarehouseQcItem.precheck_at.isnot(None))
              .filter(or_(WarehouseQcItem.sku.ilike(f"%{qq}%"),
                          WarehouseQcItem.logistics_no.ilike(f"%{qq}%"),
                          WarehouseQcItem.order_sn.ilike(f"%{qq}%"))))
        if uid:
            kq = kq.filter(WarehouseQcItem.precheck_by == uid)
        kids = (kq.order_by(WarehouseQcItem.precheck_at.desc(),
                            WarehouseQcItem.id.desc())
                .limit(n + 1).all())
    else:
        d = max(1, min(int(days or HISTORY_DEFAULT_DAYS), 90))
        rows = rows.filter(history_at >= datetime.now() - timedelta(days=d))
        got = (rows.order_by(history_at.desc())
               .limit(n + 1).all())

    
    
    merged: List[Tuple[str, Any]] = [("unit", u) for u in got] + [("kid", r) for r in kids]
    if kids:
        def _key(x):
            kind, o = x
            if kind == "kid":
                return (o.precheck_at or datetime.min, o.unit_id or 0, o.id)
            at = o.updated_at if o.status == "已终止" else (o.qc_at or o.qc_started_at or o.created_at)
            return (at or datetime.min, o.id, 0)

        merged.sort(key=_key, reverse=True)
    more = len(merged) > n
    merged = merged[:n]
    got = [o for kind, o in merged if kind == "unit"]
    kids = [o for kind, o in merged if kind == "kid"]

    
    logi: Dict[int, List[str]] = {}
    if got:
        for uid_, lno in (
            db.query(WarehouseQcItem.unit_id, WarehouseQcItem.logistics_no)
            .filter(WarehouseQcItem.unit_id.in_([u.id for u in got]))
            .all()
        ):
            if lno and lno not in logi.setdefault(uid_, []):
                logi[uid_].append(lno)
    
    combos: Dict[int, Any] = {}
    if kids:
        combos = {u.id: u for u in db.query(WarehouseQcUnit).filter(
            WarehouseQcUnit.id.in_({r.unit_id for r in kids})).all()}

    def _row(u):
        return {
            "unit_id": u.id,
            "target_sku": u.target_sku,
            "target_product_name": u.target_product_name,
            "kind": u.kind,
            "status": u.status,
            "qc_at": u.qc_at.isoformat() if u.qc_at else None,
            "qc_user_name": u.qc_user_name,
            "submitted_by_name": u.submitted_by_name,
            "qc_started_by_name": u.qc_started_by_name,
            "board_no": u.board_no,
            "plan_sn": u.plan_sn,
            "logistics_nos": logi.get(u.id, []),
            "row_type": "unit",
            "status_label": record_status_label(u),
            **({"terminated_at": _iso(u.updated_at)} if u.status == "已终止" else {}),
            "qc_started_at": u.qc_started_at.isoformat() if u.qc_started_at else None,
        }

    def _kid(r):
        c = combos.get(r.unit_id)
        return {
            "unit_id": r.unit_id,
            "item_id": r.id,
            "sku": r.sku,
            "target_sku": c.target_sku if c is not None else None,
            "combo_sku": c.target_sku if c is not None else None,
            "target_product_name": r.product_name,
            "kind": c.kind if c is not None else None,
            "status": r.status,
            "qc_at": None,
            "qc_user_name": None,
            "submitted_by_name": None,
            "qc_started_by_name": None,
            "board_no": c.board_no if c is not None else None,
            "plan_sn": c.plan_sn if c is not None else None,
            "logistics_nos": [r.logistics_no] if r.logistics_no else [],
            "row_type": "kid",
            "status_label": kid_record_label(r),
            "qc_started_at": None,
            "precheck_at": r.precheck_at.isoformat() if r.precheck_at else None,
            "precheck_by_name": r.precheck_by_name,
            "exception_id": r.exception_id,
        }

    return {"rows": [_row(o) if kind == "unit" else _kid(o) for kind, o in merged],
            "more": more,
            "days": None if qq else max(1, min(int(days or HISTORY_DEFAULT_DAYS), 90)),
            "q": qq}
















RECORDS_PAGE_MAX = 100


RECORDS_EXPORT_MAX = 5000




UNIT_RECORD_LABELS = ("待质检", "质检中", "挂起", "运营驳回", "待运营确认",
                      "待上板", "已上板", "已入库", "已终止")

KID_RECORD_LABELS = ("预检通过", "预检异常")
RECORD_STATUS_LABELS = UNIT_RECORD_LABELS + KID_RECORD_LABELS

_RECORD_DONE = "质检完成"           
_RECORD_INBOUND = "已入库"



RECORD_COLUMNS = (
    ("at", "时间", 18),
    ("status_label", "状态", 12),
    ("kind_label", "类型", 14),
    ("sku", "SKU", 22),
    ("product_name", "品名", 36),
    ("combo_sku", "所属组合品", 22),
    ("people", "人员", 30),
    ("logistics_nos", "快递单号", 26),
    ("order_sns", "采购单号", 22),
    ("board_no", "板号", 14),
    ("exception_ids", "异常单", 14),
)


def record_status_label(u) -> str:
    """单元行的状态词。

    status「质检完成」拆三档,判据与台面「待上板」(home.py)同一口径:
      板号非空                         → 已上板
      板号空 且 board_loaded_at 为空   → 待上板
      板号空 且 board_loaded_at 有值   → 已入库(上过板、整板入库后被系统腾空,见 on_unit_inbound)
    🔴 不能只看板号空不空:一板货全部入库后系统腾空这块板、把 board_no 清回 NULL,
       而 board_loaded_at 入库**不动** —— 只看板号,早已入库的单元会被标成「待上板」。
    ⚠️ 手动「下板」(unload_unit_from_board)把 board_loaded_at 一起清掉 → 回到「待上板」,这是对的。
    """
    if u.status != _RECORD_DONE:
        return u.status
    if u.board_no:
        return "已上板"
    if u.board_loaded_at is None:
        return "待上板"
    return _RECORD_INBOUND


def kid_record_label(row) -> str:
    """子件预检行的状态词:报过异常 = 预检异常,否则预检通过。"""
    return "预检异常" if row.exception_id else "预检通过"


def _unit_label_cond(U, label: str):
    """record_status_label 的 SQL 版 —— 按状态筛时用。两处判据必须一致(有测试逐档对)。"""
    from sqlalchemy import and_

    empty_board = or_(U.board_no.is_(None), U.board_no == "")
    if label == "待上板":
        return and_(U.status == _RECORD_DONE, empty_board, U.board_loaded_at.is_(None))
    if label == "已上板":
        return and_(U.status == _RECORD_DONE, U.board_no.isnot(None), U.board_no != "")
    if label == _RECORD_INBOUND:
        return and_(U.status == _RECORD_DONE, empty_board, U.board_loaded_at.isnot(None))
    return U.status == label


def build_records_query(db: Session, *, q: str = "", status: str = "",
                        operator: str = "", date_from: Optional[datetime] = None,
                        date_to: Optional[datetime] = None):
    """列表与导出共用的筛选 —— 返回 (unit_id, item_id, sort_at) 的子查询,item_id 为空 = 单元行。

    两种行 UNION 在一起按时间排,分页才对得上:
      单元行  所有质检单元,不论状态;时间 = 完成时间 → 开工时间 → 建单时间(取第一个有值的)
      子件行  预检过的点数行(precheck_at 非空),一件一行;时间 = 预检时间

    - `date_from` / `date_to` 是半开区间 [from, to),按上面那个「时间」筛。
      router 负责把用户的「到 9-20(含)」转成 9-21 0 点。
    - `operator` 按姓名模糊匹配:单元认开工人 / 提交人 / 最后操作人三个字段
      (同 history() 的「我做过的」口径),子件认预检人。
    - `q` 搜 SKU / 所属组合品 / 品名 / 快递单 / 采购单 / 板号;板号还查入库记录里的
      快照(`_unit_ids_by_board_history`)—— 板腾空后 units.board_no 已被清空。
    """
    from sqlalchemy import BigInteger, cast, null, select, union_all

    from .models import WarehouseQcUnit as U

    I = WarehouseQcItem
    st = (status or "").strip()
    if st and st not in RECORD_STATUS_LABELS:
        raise ValueError(f"未知状态「{st}」")
    qq = (q or "").strip()
    op = (operator or "").strip()
    like_q = f"%{qq}%"
    like_op = f"%{op}%"
    by_board = _unit_ids_by_board_history(db, qq) if qq else []

    parts = []
    if not st or st in UNIT_RECORD_LABELS:
        at = case((U.status == "已终止", U.updated_at),
                  else_=func.coalesce(U.qc_at, U.qc_started_at, U.created_at))
        
        
        sel = select(U.id.label("unit_id"), cast(null(), BigInteger).label("item_id"),
                     at.label("sort_at"))
        if st:
            sel = sel.where(_unit_label_cond(U, st))
        if op:
            sel = sel.where(or_(U.qc_started_by_name.ilike(like_op),
                                U.submitted_by_name.ilike(like_op),
                                U.qc_user_name.ilike(like_op)))
        if qq:
            
            sub = select(I.unit_id).where(or_(I.sku.ilike(like_q),
                                              I.product_name.ilike(like_q),
                                              I.logistics_no.ilike(like_q),
                                              I.order_sn.ilike(like_q)))
            sel = sel.where(or_(U.target_sku.ilike(like_q),
                                U.target_product_name.ilike(like_q),
                                U.board_no.ilike(like_q),
                                U.plan_sn.ilike(like_q),
                                U.id.in_(sub),
                                U.id.in_(by_board)))
        if date_from is not None:
            sel = sel.where(at >= date_from)
        if date_to is not None:
            sel = sel.where(at < date_to)
        parts.append(sel)

    if not st or st in KID_RECORD_LABELS:
        sel = (select(I.unit_id.label("unit_id"), I.id.label("item_id"),
                      I.precheck_at.label("sort_at"))
               .select_from(I).outerjoin(U, U.id == I.unit_id)
               .where(I.precheck_at.isnot(None)))
        if st == "预检通过":
            sel = sel.where(I.exception_id.is_(None))
        elif st == "预检异常":
            sel = sel.where(I.exception_id.isnot(None))
        if op:
            sel = sel.where(I.precheck_by_name.ilike(like_op))
        if qq:
            sel = sel.where(or_(I.sku.ilike(like_q),
                                I.product_name.ilike(like_q),
                                I.logistics_no.ilike(like_q),
                                I.order_sn.ilike(like_q),
                                U.target_sku.ilike(like_q),
                                U.board_no.ilike(like_q),
                                U.plan_sn.ilike(like_q),
                                I.unit_id.in_(by_board)))
        if date_from is not None:
            sel = sel.where(I.precheck_at >= date_from)
        if date_to is not None:
            sel = sel.where(I.precheck_at < date_to)
        parts.append(sel)

    stmt = parts[0] if len(parts) == 1 else union_all(*parts)
    return stmt.subquery("qc_records")


def _records_page(db: Session, sub, *, offset: int, limit: int):
    """按时间倒序取一页键。同一时刻再按单元号、点数行号倒序,翻页不会漏行重行。"""
    from sqlalchemy import select

    return db.execute(
        select(sub.c.unit_id, sub.c.item_id)
        .order_by(sub.c.sort_at.desc(), sub.c.unit_id.desc(),
                  func.coalesce(sub.c.item_id, 0).desc())
        .offset(offset).limit(limit)
    ).all()


def _records_count(db: Session, sub) -> int:
    from sqlalchemy import select

    return int(db.execute(select(func.count()).select_from(sub)).scalar() or 0)


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _record_rows(db: Session, keys) -> List[Dict[str, Any]]:
    """把一页键展开成行。单元 / 点数行 / 每单元的快递单·采购单·异常单各一条批量查询,
    不在循环里逐行查(N+1;有测试按查询条数钉着)。"""
    from .models import WarehouseQcUnit as U

    I = WarehouseQcItem
    unit_ids = {k.unit_id for k in keys if k.unit_id is not None}
    item_ids = [k.item_id for k in keys if k.item_id is not None]
    units = ({u.id: u for u in db.query(U).filter(U.id.in_(unit_ids)).all()}
             if unit_ids else {})
    kids = ({r.id: r for r in db.query(I).filter(I.id.in_(item_ids)).all()}
            if item_ids else {})

    whole = [k.unit_id for k in keys if k.item_id is None]
    logi: Dict[int, List[str]] = {}
    orders: Dict[int, List[str]] = {}
    excs: Dict[int, List[int]] = {}
    if whole:
        for uid_, lno, osn, eid in (
            db.query(I.unit_id, I.logistics_no, I.order_sn, I.exception_id)
            .filter(I.unit_id.in_(whole)).order_by(I.id).all()
        ):
            if lno and lno not in logi.setdefault(uid_, []):
                logi[uid_].append(lno)
            if osn and osn not in orders.setdefault(uid_, []):
                orders[uid_].append(osn)
            if eid and eid not in excs.setdefault(uid_, []):
                excs[uid_].append(eid)

    from .assembly_exceptions import reports_for_units
    assembly_reports = reports_for_units(db, whole)
    for uid_, reports in assembly_reports.items():
        for report in reports:
            if report["exception_id"] not in excs.setdefault(uid_, []):
                excs[uid_].append(report["exception_id"])

    out: List[Dict[str, Any]] = []
    for k in keys:
        if k.item_id is None:
            u = units.get(k.unit_id)
            if u is not None:
                record = _unit_record(u, logi.get(u.id, []), orders.get(u.id, []), excs.get(u.id, []))
                record["assembly_exception_reports"] = assembly_reports.get(u.id, [])
                out.append(record)
        else:
            r = kids.get(k.item_id)
            if r is not None:
                out.append(_kid_record(r, units.get(r.unit_id)))
    return out


def _unit_record(u, logistics_nos, order_sns, exception_ids) -> Dict[str, Any]:
    at = u.updated_at if u.status == "已终止" else (u.qc_at or u.qc_started_at or u.created_at)
    people = []
    if u.qc_started_by_name:
        people.append(f"开工 {u.qc_started_by_name}")
    if u.submitted_by_name:
        people.append(f"提交 {u.submitted_by_name}")
    if u.qc_user_name and u.qc_user_name not in (u.qc_started_by_name,
                                                 u.submitted_by_name):
        people.append(f"最后操作 {u.qc_user_name}")
    kind_label = "组合品" if u.kind == "combo" else "单品"
    if u.is_new_product:
        kind_label += " · 新品"
    return {
        "key": f"u{u.id}",
        "row_type": "unit",
        "unit_id": u.id,
        "item_id": None,
        "sku": u.target_sku,
        "target_sku": u.target_sku,
        "combo_sku": None,
        "product_name": u.target_product_name,
        "kind": u.kind,
        "kind_label": kind_label,
        "is_new_product": bool(u.is_new_product),
        "status_label": record_status_label(u),
        "qc_started_by_name": u.qc_started_by_name,
        "submitted_by_name": u.submitted_by_name,
        "qc_user_name": u.qc_user_name,
        "precheck_by_name": None,
        "people": " · ".join(people),
        "qc_started_at": _iso(u.qc_started_at),
        "qc_at": _iso(u.qc_at),
        "precheck_at": None,
        "at": _iso(at),
        "logistics_nos": list(logistics_nos),
        "order_sns": list(order_sns),
        "board_no": u.board_no,
        "plan_sn": u.plan_sn,
        "exception_ids": list(exception_ids),
    }


def _kid_record(r, u) -> Dict[str, Any]:
    return {
        "key": f"k{r.id}",
        "row_type": "kid",
        "unit_id": r.unit_id,
        "item_id": r.id,
        "sku": r.sku,
        "target_sku": u.target_sku if u is not None else None,
        "combo_sku": u.target_sku if u is not None else None,
        "product_name": r.product_name,
        "kind": u.kind if u is not None else None,
        "kind_label": "子件",
        "is_new_product": bool(u.is_new_product) if u is not None else False,
        "status_label": kid_record_label(r),
        "qc_started_by_name": None,
        "submitted_by_name": None,
        "qc_user_name": None,
        "precheck_by_name": r.precheck_by_name,
        "people": f"预检 {r.precheck_by_name}" if r.precheck_by_name else "",
        "qc_started_at": None,
        "qc_at": None,
        "precheck_at": _iso(r.precheck_at),
        "at": _iso(r.precheck_at),
        "logistics_nos": [r.logistics_no] if r.logistics_no else [],
        "order_sns": [r.order_sn] if r.order_sn else [],
        "board_no": u.board_no if u is not None else None,
        "plan_sn": u.plan_sn if u is not None else None,
        "exception_ids": [r.exception_id] if r.exception_id else [],
    }


def records(db: Session, *, offset: int = 0, limit: int = 20,
            **filters) -> Dict[str, Any]:
    """电脑版质检记录的一页。`{total, rows}`,按时间倒序。筛选见 build_records_query。"""
    limit = max(1, min(int(limit or 20), RECORDS_PAGE_MAX))
    offset = max(0, int(offset or 0))
    sub = build_records_query(db, **filters)
    total = _records_count(db, sub)
    keys = _records_page(db, sub, offset=offset, limit=limit)
    return {"total": total, "rows": _record_rows(db, keys)}


def _record_cell(row: Dict[str, Any], key: str):
    v = row.get(key)
    if key == "at":
        return v.replace("T", " ")[:16] if v else ""
    if key == "exception_ids":
        return " / ".join(f"#{e}" for e in (v or []))
    if isinstance(v, list):
        return " / ".join(str(x) for x in v)
    return "" if v is None else v


def export_records_xlsx(db: Session, **filters) -> Tuple[bytes, int]:
    """按与列表**完全相同**的筛选导出 xlsx,列 = RECORD_COLUMNS。返回 (文件, 命中总数)。

    最多导 RECORDS_EXPORT_MAX 条(最新的那些);总数交给 router 放进响应头,
    前端据此说出「共 N 条,只导出了最新的 M 条」—— 截断必须说出来。
    """
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    sub = build_records_query(db, **filters)
    total = _records_count(db, sub)
    keys = _records_page(db, sub, offset=0, limit=RECORDS_EXPORT_MAX)
    rows = _record_rows(db, keys)

    wb = Workbook()
    ws = wb.active
    ws.title = "质检记录"
    for i, (_key, title, width) in enumerate(RECORD_COLUMNS, start=1):
        cell = ws.cell(row=1, column=i, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    for row in rows:
        ws.append([_record_cell(row, key) for key, _t, _w in RECORD_COLUMNS])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), total


def get_pack_spec(db: Session, sku: str) -> Optional[Dict[str, Any]]:
    """查这个 SKU 的打包规格。没有返回 None。"""
    from .models import WarehouseSkuPackSpec

    s = (sku or "").strip()
    if not s:
        return None
    row = (
        db.query(WarehouseSkuPackSpec)
        .filter(WarehouseSkuPackSpec.sku == s).one_or_none()
    )
    if row is None:
        return None
    got = {f: getattr(row, f) for f in _SPEC_FIELDS}
    
    if all(_spec_blank(v) for v in got.values()):
        return None
    got.update(sku=row.sku, product_name=row.product_name,
               updated_by_name=row.updated_by_name,
               updated_at=row.updated_at.isoformat() if row.updated_at else None)
    return got


def set_pack_spec(db: Session, sku: str, payload: Dict[str, Any], user, *,
                  product_name: str = "", unit_id=None) -> Optional[Dict[str, Any]]:
    """记 / 改这个 SKU 的打包规格。**upsert**,一个 SKU 一行。

    🔴 **只覆盖非空值。** 这次哪一栏留空,就不动 SKU 上已有的那一栏 ——
       「这次没填」不等于「这个 SKU 不用包材」。全空则整个跳过、不建行。
    """
    from .models import WarehouseSkuPackSpec

    s = (sku or "").strip()
    if not s:
        return None

    vals = {}
    for f in _SPEC_FIELDS:
        v = (payload or {}).get(f)
        if isinstance(v, str):
            v = v.strip()
        if not _spec_blank(v):
            vals[f] = v
    if not vals:
        return None                     

    uid, uname = _who(user)
    row = (
        db.query(WarehouseSkuPackSpec)
        .filter(WarehouseSkuPackSpec.sku == s).one_or_none()
    )
    if row is None:
        row = WarehouseSkuPackSpec(sku=s)
        db.add(row)
    for f, v in vals.items():
        setattr(row, f, v)
    row.updated_by, row.updated_by_name = uid, uname
    if (product_name or "").strip():
        row.product_name = product_name.strip()
    if unit_id:
        row.updated_from_unit_id = unit_id
    db.flush()
    return {"sku": s, **vals, "updated_by_name": uname}


def get_pack_grade(db: Session, sku: str) -> Optional[Dict[str, Any]]:
    """查这个 SKU 的打包难度。没有返回 None(**不是 0**,那会被当成「难度 0」)。"""
    from .models import WarehouseSkuPackGrade

    s = (sku or "").strip()
    if not s:
        return None
    row = (
        db.query(WarehouseSkuPackGrade)
        .filter(WarehouseSkuPackGrade.sku == s).one_or_none()
    )
    if row is None:
        return None
    return {
        "sku": row.sku, "grade": row.grade, "note": row.note,
        "product_name": row.product_name,
        "updated_by_name": row.updated_by_name,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def set_pack_grade(db: Session, sku: str, grade, user, *, note: str = "",
                   product_name: str = "", unit_id=None) -> Dict[str, Any]:
    """记 / 改这个 SKU 的打包难度。**upsert**,一个 SKU 一行。

    🔴 **组合品传主 SKU**(用户定):打包难度说的是「装成一套」的难度,
       不属于任何一个子件。调用方负责传 `unit.target_sku`,本函数不猜。
    """
    from .models import PACK_GRADE_MAX, PACK_GRADE_MIN, WarehouseSkuPackGrade

    s = (sku or "").strip()
    if not s:
        raise ValueError("SKU 不能为空")
    
    
    if isinstance(grade, float) and not grade.is_integer():
        raise ValueError(
            f"打包难度要填整数({PACK_GRADE_MIN}-{PACK_GRADE_MAX}),不能填 {grade}"
        )
    if isinstance(grade, str) and "." in grade:
        raise ValueError(
            f"打包难度要填整数({PACK_GRADE_MIN}-{PACK_GRADE_MAX}),不能填 {grade}"
        )
    try:
        g = int(grade)
    except (TypeError, ValueError):
        raise ValueError(f"打包难度要填 {PACK_GRADE_MIN}-{PACK_GRADE_MAX} 的整数")
    if not (PACK_GRADE_MIN <= g <= PACK_GRADE_MAX):
        raise ValueError(
            f"打包难度要在 {PACK_GRADE_MIN}-{PACK_GRADE_MAX} 之间,填的是 {g}"
        )

    uid, uname = _who(user)
    row = (
        db.query(WarehouseSkuPackGrade)
        .filter(WarehouseSkuPackGrade.sku == s).one_or_none()
    )
    if row is None:
        row = WarehouseSkuPackGrade(sku=s)
        db.add(row)
    row.grade = g
    row.updated_by, row.updated_by_name = uid, uname
    if note.strip():
        row.note = note.strip()
    if (product_name or "").strip():
        row.product_name = product_name.strip()
    if unit_id:
        row.updated_from_unit_id = unit_id
    db.flush()
    return {"sku": s, "grade": g, "note": row.note,
            "updated_by_name": row.updated_by_name}


def _stamp_start(unit, user=None) -> None:
    """See the collaboration README for environment and data scope."""
    if unit is None or unit.qc_started_at is not None:
        return
    unit.qc_started_at = datetime.now()
    if user is not None and unit.qc_started_by is None:
        unit.qc_started_by, unit.qc_started_by_name = _who(user)


def unit_evidence_version(unit):
    import hashlib
    import json
    fields = _UNIT_EDITABLE_NUM + _UNIT_EDITABLE_STR + _UNIT_EDITABLE_DEC + _UNIT_EDITABLE_JSON + ("grade", "sample_photos_json")
    data = {k: getattr(unit, k, None) for k in fields}
    for key in _UNIT_EDITABLE_NUM + _UNIT_EDITABLE_DEC + ("grade",):
        if isinstance(data[key], (int, float, Decimal)):
            data[key] = format(Decimal(str(data[key])).normalize(), "f")
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def save_unit_evidence(unit, payload):
    """只保存本次记录的原始资料；不写 SKU 共用档案，不代表质检通过。"""
    for key in _UNIT_EDITABLE_NUM:
        if key in payload:
            v = payload[key]
            setattr(unit, key, None if v is None or v == "" else int(v))
    for key in _UNIT_EDITABLE_STR:
        if key in payload:
            v = payload[key]
            setattr(unit, key, (str(v).strip() or None) if v is not None else None)
    for key in _UNIT_EDITABLE_DEC:
        if key in payload:
            v = payload[key]
            setattr(unit, key, None if v is None or v == "" else Decimal(str(v)))
    if "sample_photos" in payload:
        
        
        unit.sample_photos_json = [
            ({**p, "kind": PHOTO_KIND_ALIASES.get(p.get("kind"), p.get("kind"))}
             if isinstance(p, dict) and p.get("kind") else p)
            for p in (payload.get("sample_photos") or [])
        ]

    
    
    
    if "package_materials" in payload:
        payload["package_materials_json"] = normalize_pack_materials(
            payload.get("package_materials"))
    if "special_packings" in payload:
        payload["special_packings_json"] = normalize_pack_names(
            payload.get("special_packings"))
    if "special_cases" in payload:
        payload["special_cases_json"] = normalize_pack_names(
            payload.get("special_cases"))
    for key in _UNIT_EDITABLE_JSON:
        if key in payload:
            setattr(unit, key, payload[key] or [])


def save_unit(db: Session, unit_id: int, payload: Dict[str, Any], user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    from .quantity_operations import assert_active_work
    assert_active_work(db, unit.id)
    _assert_not_terminated(unit)
    if unit.status == "挂起":
        raise ValueError("该单元已挂起,请先恢复再录入")
    if unit.status == "待运营确认":
        
        
        
        raise ValueError("已提交运营确认，资料已锁定。如需修改，请先撤回提交。")
    if unit.status == "质检完成":
        
        
        
        dims = {key for key, _ in _SPEC_EDIT_FIELDS}
        payload = {k: v for k, v in payload.items() if k not in dims}

    if not arrival_scope.fixed(unit):
        
        
        arrival_scope.submission(db, unit)

    save_unit_evidence(unit, payload)

    
    
    
    if payload.get("grade") not in (None, "") and unit.target_sku:
        try:
            with db.begin_nested():
                set_pack_grade(db, unit.target_sku, payload["grade"], user,
                               product_name=unit.target_product_name or "",
                               unit_id=unit.id)
        except ValueError:
            raise                                  
        except Exception as exc:                   # noqa: BLE001
            print(f"[pw-qc] 回写 SKU 打包难度跳过(不影响质检): {exc}")

    
    
    
    if unit.target_sku:
        try:
            with db.begin_nested():
                set_pack_spec(db, unit.target_sku, payload, user,
                              product_name=unit.target_product_name or "",
                              unit_id=unit.id)
        except Exception as exc:                   # noqa: BLE001
            print(f"[pw-qc] 回写 SKU 打包规格跳过(不影响质检): {exc}")

    unit.qc_user_id, unit.qc_user_name = _who(user)
    _stamp_start(unit, user)
    if unit.status in ("待质检", "运营驳回"):
        unit.status = "质检中"
    db.flush()
    return _unit_brief(unit)




















_SPEC_EDIT_FIELDS = (("length_cm", "长"), ("width_cm", "宽"), ("height_cm", "高"),
                     ("weight_g", "毛重"))

_SPEC_EDIT_LABEL_FIELDS = ("length_cm", "width_cm", "height_cm")


_SPEC_EDIT_QUANT = {"length_cm": "0.01", "width_cm": "0.01", "height_cm": "0.01",
                    "weight_g": "0.001"}


_SPEC_EDIT_MAX = 99999999

SPEC_EDIT_EVENT_ACTIONS = ("spec_edit", "reopen")


_SPEC_EDIT_RELABEL_MARK = "面单需重打"


def _spec_txt(v) -> str:
    """记录里写人读的数:25.00 → 25、1.50 → 1.5;没填过写「未填」。"""
    if v is None:
        return "未填"
    return format(Decimal(str(v)).normalize(), "f")


def _relabel_unit_ids(db: Session, *, since: Optional[datetime] = None,
                      unit_ids: Optional[List[int]] = None) -> set:
    """改过面单上尺寸的单元 id:spec_edit 改到了长 / 宽 / 高,或新品 reopen(退回重新确认)。

    `since` 只看这之后的记录(打印台的天数窗口);`unit_ids` 只看这几单。
    fail-soft + SAVEPOINT:确认记录表不可用时当作没有 —— 打印台照常,只少了补列与标记。
    """
    from .models import WarehouseQcReviewEvent as E

    if unit_ids is not None and not unit_ids:
        return set()
    try:
        with db.begin_nested():
            q = db.query(E.unit_id, E.action, E.reason).filter(
                E.action.in_(SPEC_EDIT_EVENT_ACTIONS))
            if since is not None:
                q = q.filter(E.created_at >= since)
            if unit_ids is not None:
                q = q.filter(E.unit_id.in_(list(unit_ids)))
            rows = q.all()
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.spec_edit.relabel_lookup_failed: %s", exc)
        return set()
    return {int(uid) for uid, action, reason in rows
            if action == "reopen" or _SPEC_EDIT_RELABEL_MARK in str(reason or "")}


def last_spec_edit(db: Session, unit_id: int) -> Optional[Dict[str, Any]]:
    """这一单最近一次改尺寸重量(spec_edit / reopen)—— 录入屏卡下那一行「由谁、何时修改」。"""
    from .models import WarehouseQcReviewEvent as E

    try:
        with db.begin_nested():
            e = (db.query(E)
                 .filter(E.unit_id == unit_id, E.action.in_(SPEC_EDIT_EVENT_ACTIONS))
                 .order_by(E.created_at.desc(), E.id.desc())
                 .first())
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.spec_edit.last_lookup_failed unit=%s: %s", unit_id, exc)
        return None
    if e is None:
        return None
    return {"action": e.action, "actor_name": e.actor_name,
            "at": e.created_at.isoformat() if e.created_at else None}


def spec_edit_info(db: Session, unit) -> Dict[str, Any]:
    """录入屏「包装后尺寸重量」卡在质检完成之后要的事实(#13)。

    - `board_status`:所在板的状态 —— 新品只在待上板时可退回重新确认,已上板(装载中)要先下板,
      已封板 / 组装中 / 已入库不可改,三种话不一样,光看单元上的板号分不出来;
    - `relabel`:面单因为改了尺寸被撤回、还没重打(打印台那一行标「尺寸已修改 · 需重打」);
      已入库的不算 —— 面单早跟着货走了,打印台也不再列它;
    - `last_edit`:最近一次修改记录。

    🔴 故意**不**塞进 GET /units/{id}(unit_detail):那是入库扫面单的热路径,打印台批量取面单
       也走它(一次上百单),多一次查询就是多上百次。只有质检完成的单元,录入屏才来调这一条。
    """
    board_status = None
    no = (unit.board_no or "").strip()
    if no:
        b = db.query(WarehouseBoard).filter(WarehouseBoard.board_no == no).one_or_none()
        board_status = b.status if b is not None else None
    inbound = _unit_inbounded(db, unit)
    relabel = (unit.label_printed_at is None
               and not inbound
               and bool(_relabel_unit_ids(db, unit_ids=[unit.id])))
    return {
        "unit_id": unit.id,
        "board_status": board_status,
        "relabel": relabel,
        
        "inbound": inbound,
        "label_printed": unit.label_printed_at is not None,
        "last_edit": last_spec_edit(db, unit.id),
    }


def _unit_inbounded(db: Session, unit) -> bool:
    """See the collaboration README for environment and data scope."""
    if record_status_label(unit) == _RECORD_INBOUND:
        return True
    try:
        from purchase_warehouse.inbound.models import WarehouseInboundRecord

        with db.begin_nested():
            hit = (db.query(WarehouseInboundRecord.unit_id)
                   .filter(WarehouseInboundRecord.unit_id == unit.id).first())
        return hit is not None
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.spec_edit.inbound_lookup_failed unit=%s: %s", unit.id, exc)
        return False


def edit_unit_spec(db: Session, unit_id: int, payload: Dict[str, Any], user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from decimal import ROUND_HALF_UP, InvalidOperation

    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id, with_for_update=True)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.status != "质检完成":
        raise ValueError(f"该单元当前为「{unit.status}」，仅质检完成的单元可修改尺寸重量")
    if unit.is_new_product:
        raise ValueError("新品修改需重新确认，请使用「修改尺寸重量（需重新确认）」")

    new: Dict[str, Any] = {}
    for key, label in _SPEC_EDIT_FIELDS:
        v = payload.get(key)
        if v is None or v == "":
            new[key] = getattr(unit, key)            
            continue
        try:
            d = Decimal(str(v))
        except (InvalidOperation, ValueError):
            raise ValueError(f"{label}须为数值")
        if not d.is_finite() or d <= 0:
            raise ValueError(f"{label}须大于 0")
        if d > _SPEC_EDIT_MAX:
            raise ValueError(f"{label}数值过大，请核对")
        d = d.quantize(Decimal(_SPEC_EDIT_QUANT[key]), rounding=ROUND_HALF_UP)
        if d <= 0:                                   
            raise ValueError(f"{label}须大于 0")
        new[key] = d
    blank = [label for key, label in _SPEC_EDIT_FIELDS if new[key] is None]
    if blank:
        raise ValueError(f"{'、'.join(blank)}未填写")

    old = {key: getattr(unit, key) for key, _ in _SPEC_EDIT_FIELDS}
    changed = [(key, label) for key, label in _SPEC_EDIT_FIELDS
               if old[key] is None or Decimal(str(old[key])) != new[key]]
    if not changed:
        raise ValueError("尺寸重量未修改")

    for key, _ in changed:
        setattr(unit, key, new[key])
    reason = " · ".join(f"{label} {_spec_txt(old[key])}→{_spec_txt(new[key])}"
                        for key, label in changed)
    inbound = _unit_inbounded(db, unit)
    
    
    
    relabel = ((not inbound) and unit.label_printed_at is not None
               and any(key in _SPEC_EDIT_LABEL_FIELDS for key, _ in changed))
    if relabel:
        unit.label_printed_at = None
        unit.label_printed_by_name = None
        reason = f"{reason} · {_SPEC_EDIT_RELABEL_MARK}"

    now = datetime.now()
    stamp = now.isoformat(timespec="seconds")
    _record_review_event(db, unit, action="spec_edit", user=user, via="web", at=now,
                         reason=reason)
    
    
    
    
    
    prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
    unit.lingxing_json = {
        **{k: v for k, v in prev.items() if k not in ("auto_attempts", "next_retry_at")},
        "pending": True, LINGXING_AUTO_MARK: 1, "queued_at": stamp, "content_at": stamp,
    }
    db.flush()

    _, uname = _who(user)
    logger.info("event=qc.unit.spec_edit unit=%s sku=%s by=%s change=%r relabel=%s inbound=%s",
                unit.id, unit.target_sku, uname, reason, relabel, inbound)

    got = _unit_brief(unit)
    got.update({
        "length_cm": float(unit.length_cm), "width_cm": float(unit.width_cm),
        "height_cm": float(unit.height_cm), "weight_g": float(unit.weight_g),
        "requeued_label": relabel,
        "inbound": inbound,
        "lingxing": unit.lingxing_json,
        "lingxing_state": lingxing_state(unit.lingxing_json),
        
        "spec_edit": spec_edit_info(db, unit),
    })
    return got


def _assert_has_process_plan(db: Session, unit) -> None:
    """See the collaboration README for environment and data scope."""
    if unit is None or unit.plan_source != "missing_ptp":
        return
    refresh_missing_ptp(db, unit)          
    if unit.plan_source == "missing_ptp":
        raise ValueError(
            f"这批是组合品「{unit.target_sku}」,但还没有加工计划(PTP)。"
            "点数已经保存,请联系采购补建后再提交 —— "
            "没有加工计划,组装不知道要装成什么。"
        )


def _assert_children_all_arrived(db: Session, unit) -> None:
    """See the collaboration README for environment and data scope."""
    if unit is None or unit.kind != "combo" or unit.plan_source != "ptp":
        return
    
    
    got = unit_readiness(db, unit.id)
    if got.get("ready"):
        return

    
    
    
    unknown = got.get("unknown_children") or []
    if unknown:
        raise ValueError(
            f"组合品「{unit.target_sku}」的子件采购来源没查到"
            f"({'、'.join(str(x) for x in unknown)}),现在**判不了**到齐没有 —— "
            "多半是采购系统连不上。点数已经保存,过几分钟重进这一单会自动重查;"
            "一直不行找 IT,别去催采购。"
        )
    missing = [
        c["sku"] for c in got.get("children", [])
        if c.get("arrived") is False and c.get("sku")
    ]
    raise ValueError(
        f"组合品「{unit.target_sku}」的子件还没到齐,不能提交质检 —— "
        + (f"还差 {'、'.join(missing)}。" if missing else "")
        + "质检要打的是整套的样品,少一件就做不出来。点数已经保存,等货到了再提交。"
    )










NEW_PRODUCT_KEYWORD = "新品"


def pp_says_new(plan_remark) -> bool:
    """PP 的计划备注写了「新品」吗。"""
    return NEW_PRODUCT_KEYWORD in (plan_remark or "")


def fetch_plan_remark(unit) -> Optional[str]:
    """取这一单的 PP 计划备注:**快照优先,空了实时补一次**。

    🔴 补查这一步不是可有可无的:`erp_purchase_plans` 是我们自己**每 30 分钟**
       增量同步的,收货建单那一刻新开的 PP 很可能还没同步进来,而质检提交
       往往是几小时甚至几天以后 —— 那时候就查得到了。

    源库不可达 / 没这张 PP / 没 PP 号 → None(交给领星那一档判)。**整段不抛。**
    """
    if unit.plan_remark is not None:
        return unit.plan_remark
    sn = (getattr(unit, "plan_sn", "") or "").strip()
    if not sn:
        return None
    try:
        from .combo_source import fetch_plan
        return (fetch_plan(sn) or {}).get("plan_remark")
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-qc] PP 备注补查失败(降级到领星判据): {exc}")
        return None


def sku_qc_done_and_pushed(db: Session, unit) -> bool:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    q = (db.query(WarehouseQcUnit.lingxing_json)
           .filter(WarehouseQcUnit.target_sku == unit.target_sku,
                   WarehouseQcUnit.status == "质检完成"))
    if unit.id is not None:
        q = q.filter(WarehouseQcUnit.id != unit.id)
    return any(isinstance(x, dict) and x.get("ok") for (x,) in q.all())


def _has_rejected_review(unit) -> bool:
    
    return bool(getattr(unit, "review_reason", None)
                and unit.status in ("运营驳回", "质检中"))


def judge_is_new(db: Session, unit, *, mode: Optional[str],
                 plan_remark: Optional[str]) -> bool:
    """See the collaboration README for environment and data scope."""
    
    if _has_rejected_review(unit) or reconfirm_note(db, unit) is not None:
        return True
    if pp_says_new(plan_remark):
        return not sku_qc_done_and_pushed(db, unit)
    return mode != "reuse_all"


def resolve_is_new(db: Session, unit, *, fetch=None, fetch_remark=None) -> bool:
    """这一单是不是**新品** —— 决定要不要走运营确认。判据见 `judge_is_new`。

    结果落 `unit.is_new_product` 快照:**提交那一刻是不是新品是历史事实**。
    不能事后重查 —— 我们自己一回写,领星那边就变成老品了,再查会得出相反答案。
    仓库 BI 的「新品/老品 × 单品/组合品」四象限工作量与时效读的就是这个快照,
    所以历史统计也不会因为领星档案后来被改而漂。
    """
    if _has_rejected_review(unit):
        return True

    from .reuse import fetch_reuse

    remark = (fetch_remark or fetch_plan_remark)(unit)
    if pp_says_new(remark):
        
        return judge_is_new(db, unit, mode=None, plan_remark=remark)

    f = fetch or fetch_reuse
    try:
        mode = (f(unit.target_sku) or {}).get("mode")
    except Exception:                                   # noqa: BLE001
        mode = "unavailable"
    return judge_is_new(db, unit, mode=mode, plan_remark=remark)


def review_recipient_names(db: Session, unit) -> List[str]:
    """显示与确认通知同一套账号匹配结果，不把 PP 发起人当成唯一收件人。"""
    from auth.models import User
    try:
        with db.begin_nested():
            ids = review_recipient_ids(db, unit)
            return [u.full_name or u.username for u in db.query(User)
                    .filter(User.id.in_(ids)).order_by(User.id).all()] if ids else []
    except Exception:
        logger.warning("qc.review.recipient_names_failed unit=%s", unit.id, exc_info=True)
        return []


def notify_ops_review(db: Session, unit, operator_id=None):
    """See the collaboration README for environment and data scope."""
    from messages.models import Message

    uids = review_recipient_ids(db, unit)
    if not uids:
        
        
        
        logger.warning(
            "qc.review.notify.no_recipient unit=%s sku=%s plan_sn=%s developer=%r "
            "plan_creator=%r plan_purchaser=%r",
            unit.id, unit.target_sku, unit.plan_sn, unit.product_developer,
            unit.plan_creator, unit.plan_purchaser)
        return None

    def _d(v):
        return "-" if v is None else v

    lines = [
        f"- 交付 SKU **{unit.target_sku or '-'}**({_d(unit.target_product_name)})",
        f"- 采购计划 {_d(unit.plan_sn)} · {'组合品' if unit.kind == 'combo' else '独立品'}",
        f"- 包装后尺寸 {_d(unit.length_cm)} × {_d(unit.width_cm)} × {_d(unit.height_cm)} cm",
        f"- 毛重 {_d(unit.weight_g)} g",
        f"- 质检员 {_d(unit.qc_user_name)}",
    ]
    
    
    prev = reconfirm_note(db, unit)
    if prev:
        lines.insert(4, f"- **重新确认** · {prev}")
    if unit.package_material or unit.package_method:
        lines.append(f"- 包材/打包 {_d(unit.package_material)} / {_d(unit.package_method)}")
    photos = photo_urls(unit.sample_photos_json)
    if photos:
        lines.append("- 照片：" + " ".join(
            f"[图{i + 1}]({u})" for i, u in enumerate(photos)
        ))
    lack = missing_photo_kinds(unit.sample_photos_json)
    if lack:
        
        lines.append(f"- ⚠️ 还缺：{'、'.join(lack)}")

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(
            
            
            
            
            f"- [👉 点此确认 · {unit.target_sku}]"
            f"({product_confirmation_url(base, unit.id)})"
        )
    else:
        
        lines.append("- 请到「运营工作台 · 仓库确认」的「新品确认」页签处理")

    msg = Message(
        title=f"新品质检资料待确认：{unit.target_sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=uids,
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()          
    return msg


def _ptp_urge_recipients(unit) -> List[str]:
    """See the collaboration README for environment and data scope."""
    names = [(unit.plan_purchaser or "").strip(), (unit.plan_creator or "").strip()]
    if not (unit.plan_purchaser or "").strip():
        cfg = ((config.get("purchase_warehouse") or {}).get("qc_ptp_urge") or {})
        names += [str(x).strip() for x in (cfg.get("purchaser_fallback") or [])]
    return [n for n in names if n]


def notify_ptp_missing(db: Session, unit, order_sns=None, operator=None):
    """See the collaboration README for environment and data scope."""
    from messages.models import Message

    from purchase_warehouse.services import _resolve_portal_user_ids

    uids = _resolve_portal_user_ids(db, _ptp_urge_recipients(unit))
    if not uids:
        
        
        
        logger.warning(
            "qc.ptp_urge.no_recipient unit=%s sku=%s purchaser=%r creator=%r",
            unit.id, unit.target_sku, unit.plan_purchaser, unit.plan_creator)
        return notify_contact_missing(
            db, unit, who_kind="purchaser",
            who_name=unit.plan_purchaser or unit.plan_creator,
            operator_id=getattr(operator, "id", None))

    def _d(v):
        return "-" if v in (None, "") else v

    pos = [x for x in (order_sns or []) if x]
    lines = [
        f"- 交付 SKU **{_d(unit.target_sku)}**({_d(unit.target_product_name)})",
        f"- 采购计划 **{_d(unit.plan_sn)}**",
        
        f"- 采购单 {('、'.join(pos) if pos else '-')}",
        f"- 目的仓 {_d(unit.warehouse_name)}",
        f"- 提醒人 {_d(getattr(operator, 'full_name', None) or getattr(operator, 'username', None))}",
        "",
        "这批货**已经到仓**,但采购计划下面没有加工计划(PTP) —— "
        "质检打不出样、组装不知道要装成什么,货停在质检区。请补建后知会一声。",
    ]

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"- [👉 看这一单]({base}/#/warehouse-qc/workbench)")

    msg = Message(
        title=f"缺加工计划待补建：{unit.target_sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=uids,
        popup=False, push_feishu=True, is_active=True,
        sender_id=getattr(operator, "id", None),
    )
    db.add(msg)
    db.flush()          
    return msg


def urge_ptp(db: Session, unit_id: int, user):
    """点「提醒采购补加工计划」。返回 (brief, msg) —— msg 交给 router 去 add_task。

    幂等:**再点一次只更新时间,不堆行**(与加急标记同口径)。现场会连点,
    也会隔天再催一次,两种都要能用同一个按钮。
    """
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.plan_source != "missing_ptp":
        
        
        raise ValueError("这一单已经有加工计划了,不用再催 —— 刷新一下就能继续做。")

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .all()
    )
    order_sns = sorted({r.order_sn for r in rows if r.order_sn})

    msg = notify_ptp_missing(db, unit, order_sns=order_sns, operator=user)
    uid, uname = _who(user)
    unit.ptp_urged_at = datetime.now()
    unit.ptp_urged_by, unit.ptp_urged_by_name = uid, uname
    unit.ptp_urge_msg_id = msg.id if msg is not None else None
    db.flush()
    return _unit_brief(unit), msg


def notify_qc_rejected(db: Session, unit, operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not unit or not unit.qc_user_id:
        return None

    from messages.models import Message

    def _d(v):
        return "-" if v is None else v

    lines = [
        f"- 交付 SKU **{unit.target_sku or '-'}**({_d(unit.target_product_name)})",
        f"- 采购计划 {_d(unit.plan_sn)}",
        f"- 驳回原因：**{_d(unit.review_reason)}**",
        f"- 驳回人：{_d(unit.review_user_name)}",
    ]
    lack = missing_photo_kinds(unit.sample_photos_json)
    if lack:
        lines.append(f"- ⚠️ 还缺：{'、'.join(lack)}")

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        
        lines.append(f"- [👉 回质检工作台重做]({base}/#/warehouse-qc/workbench)")
    else:
        lines.append("- 请回「云仓质检 · 质检工作台」重扫这一票，按原因改完再提交")

    msg = Message(
        title=f"质检资料被驳回：{unit.target_sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=[unit.qc_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()          
    return msg


def notify_contact_missing(db: Session, unit, *, who_kind: str,
                           who_name: Optional[str] = None, operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not unit or not unit.qc_user_id:
        logger.warning("qc.contact_missing.no_qc_user unit=%s kind=%s name=%r",
                       getattr(unit, "id", None), who_kind, who_name)
        return None

    from messages.models import Message

    label = {"ops": "运营", "purchaser": "采购员"}.get(who_kind, who_kind)
    name = (who_name or "").strip()

    
    
    
    
    
    
    
    buyer = (getattr(unit, "plan_purchaser", "") or "").strip()

    lines = [
        f"- 交付 SKU **{unit.target_sku or '-'}**({unit.target_product_name or '-'})",
        f"- 采购计划 {unit.plan_sn or '-'}",
        f"- 联系不上：{label}{('「' + name + '」') if name else '（这单没填）'}",
    ]
    if buyer and buyer != name:
        lines.append(f"- **这单的采购员是「{buyer}」，找他**")
    else:
        lines.append("- **这单也没有采购员，请自己去找**")
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"- [👉 回质检工作台]({base}/#/warehouse-qc/workbench)")

    msg = Message(
        title=f"联系不上{label}：{unit.target_sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=[unit.qc_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()
    return msg


def notify_offline_confirmed(db: Session, unit, *, lingxing_ok: bool,
                            lingxing_msg: str = "", operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not unit:
        return None

    from messages.models import Message
    from purchase_warehouse.services import _resolve_portal_user_ids

    claimed = (unit.review_offline_by_name or "").strip()
    uids = [i for i in _resolve_portal_user_ids(db, [claimed]) if i != operator_id]
    fallback = False
    if not uids:
        fallback = True
        uids = [i for i in _resolve_portal_user_ids(
            db, [unit.plan_creator, unit.plan_purchaser]) if i != operator_id]
    if not uids:
        logger.warning("qc.review.offline.no_recipient unit=%s sku=%s claimed=%r "
                       "plan_creator=%r plan_purchaser=%r",
                       unit.id, unit.target_sku, claimed,
                       unit.plan_creator, unit.plan_purchaser)
        return None

    when = unit.review_at.strftime("%m-%d %H:%M") if unit.review_at else ""
    tail = f" · {unit.review_offline_note}" if unit.review_offline_note else ""
    lines = [
        f"- 交付 SKU **{unit.target_sku or '-'}**({unit.target_product_name or '-'})",
        f"- 采购计划 {unit.plan_sn or '-'}",
        f"- 和你确认过：{unit.review_user_name or '-'}（质检）· {when}{tail}",
    ]
    if lingxing_ok:
        lines.append("- 资料已录入领星")
    else:
        
        lines.append(f"- ⚠️ **领星没写进去**（{lingxing_msg or '未知原因'}）—— "
                     "照片与尺寸重量还没同步到领星")
    if fallback:
        
        lines.append(f"- （没找到「{claimed}」这个人，这条先发给你）")
    lines.append(f"- 没这回事的话，找{unit.review_user_name or '质检'}说一声")

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"- [👉 看这一单]({product_confirmation_url(base, unit.id)})")
    else:
        lines.append("- 请到「运营工作台 · 仓库确认」的「新品确认」页签查看处理记录。")

    msg = Message(
        title=f"{unit.target_sku or ''} 的资料已确认通过".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=uids,
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()
    return msg


def notify_qc_approved(db: Session, unit, operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not unit or not unit.qc_user_id:
        logger.warning("qc.review.approved.no_qc_user unit=%s sku=%s",
                       getattr(unit, "id", None), getattr(unit, "target_sku", None))
        return None

    from messages.models import Message

    def _d(v):
        return "-" if v is None else v

    lines = [
        f"- 交付 SKU **{unit.target_sku or '-'}**({_d(unit.target_product_name)})",
        f"- 采购计划 {_d(unit.plan_sn)}",
        f"- 确认人：{_d(unit.review_user_name)}",
        "- 新品资料已确认通过，状态：**待上板**",
        "- 领星同步结果请查看本单详情；确认通过不代表照片与尺寸重量已写入领星。",
    ]
    
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(f"- [👉 前往收板]({base}/#/warehouse-qc/board)")
    else:
        lines.append("- 请在「质检 › 收板」上板")

    msg = Message(
        title=f"新品资料已通过：{unit.target_sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=[unit.qc_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()          
    return msg


def _settle_unit_approved(db: Session, u, at) -> None:
    """See the collaboration README for environment and data scope."""
    rows = arrival_scope.submission(db, u)
    if u.status == "挂起" or any(r.status == "挂起" for r in rows):
        raise ValueError("本次到货已暂停，请先由质检恢复并重新提交资料确认")
    u.review_reason = None
    u.status = "质检完成"
    if u.qc_at is None:
        u.qc_at = at
    for r in rows:
        if r.status != "质检完成":
            r.status = "质检完成"
            r.qc_at = at
    db.flush()
    for r in rows:
        mark_resupply_done(db, r)
    for pid in sorted({r.package_id for r in rows if r.package_id}):
        sync_package_status(db, pid)


def _queue_review_lingxing(unit, at) -> None:
    """See the collaboration README for environment and data scope."""
    stamp = at.isoformat(timespec="seconds")
    prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
    unit.lingxing_json = {
        **{k: v for k, v in prev.items() if k not in ("auto_attempts", "next_retry_at")},
        "pending": True, LINGXING_AUTO_MARK: 1,
        "queued_at": stamp, "content_at": stamp,
    }


def offline_confirm(db: Session, unit_id: int, *, offline_by: str,
                   note: Optional[str], user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    who = (offline_by or "").strip()
    if not who:
        raise ValueError("要填「和谁确认的」—— 没有这个名字,这条放行就查不到源头")

    
    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.status != "待运营确认":
        raise ValueError(f"该单元当前是「{unit.status}」,不在待确认状态")
    
    reconfirm = reconfirm_note(db, unit) is not None

    uid, uname = _who(user)
    
    
    
    
    
    
    named = []
    try:
        with db.begin_nested():
            from purchase_warehouse.services import _resolve_portal_user_ids

            named = _resolve_portal_user_ids(db, [who])
    except Exception:                       # noqa: BLE001
        logger.warning("qc.review.offline.name_lookup_failed unit=%s who=%r",
                       unit_id, who, exc_info=True)
    if uid and uid in named:
        raise ValueError("「和谁确认的」不能填自己 —— 得是那位运营")

    at = datetime.now()
    unit.review_user_id, unit.review_user_name = uid, uname
    unit.review_at = at
    unit.review_offline_by_name = who
    unit.review_offline_note = (note or "").strip() or None
    _settle_unit_approved(db, unit, at)
    _queue_review_lingxing(unit, at)
    
    _record_review_event(db, unit, action="offline_confirm", user=user, via="offline",
                         at=at, offline_by=who, offline_note=unit.review_offline_note)

    
    pending = 0
    _sku = (unit.target_sku or "").strip()
    if _sku:
        pending = (
            db.query(WarehouseQcUnit)
            .filter(WarehouseQcUnit.target_sku == _sku,
                    WarehouseQcUnit.status == "待运营确认",
                    WarehouseQcUnit.id != unit.id,
                    ~WarehouseQcUnit.id.in_(
                        db.query(WarehouseQcItem.unit_id).filter(
                            WarehouseQcItem.unit_id.isnot(None),
                            WarehouseQcItem.status == "挂起")))
            .count()
        )

    logger.info("event=qc.review.offline unit=%s sku=%s by=%s claimed=%r note=%r "
                "pending_siblings=%d",
                unit.id, unit.target_sku, uname, who,
                unit.review_offline_note, pending)

    got = _unit_brief(unit)
    got["pending_siblings"] = pending
    got["offline_by_resolved"] = bool(named)
    got["reconfirm"] = reconfirm
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "qc", unit, review=True)
    return got


def _already_reviewed_msg(unit) -> str:
    """See the collaboration README for environment and data scope."""
    when = unit.review_at.strftime("%m-%d %H:%M") if unit.review_at else ""
    who = unit.review_user_name
    if unit.status == "质检完成" and unit.review_offline_by_name:
        return (f"已由 {unit.review_offline_by_name} 在系统外确认"
                f"（质检 {who or '?'} 代录{'，' + when if when else ''}）")
    if unit.status == "质检完成" and who:
        return f"已由 {who} 于 {when} 确认通过"
    if unit.status == "运营驳回" and who:
        return f"已由 {who} 于 {when} 驳回"
    return f"该单元当前是「{unit.status}」,不在待确认状态"


def review_unit(db: Session, unit_id: int, *, approve: bool,
                reason: Optional[str], user, via: str = "web",
                round_token: Optional[str] = None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    
    
    with db.no_autoflush:
        identity = db.get(WarehouseQcUnit, unit_id)
        candidates = ((db.query(WarehouseQcUnit.id, WarehouseQcUnit.plan_sn,
                                WarehouseQcUnit.target_sku)
                       .filter(WarehouseQcUnit.target_sku == identity.target_sku,
                               WarehouseQcUnit.status == "待运营确认").all())
                      if identity is not None else [])
    if identity is not None and not any(candidate.id == unit_id for candidate in candidates):
        candidates.append((identity.id, identity.plan_sn, identity.target_sku))
    for plan, sku in sorted({(candidate[1] or "", candidate[2] or "") for candidate in candidates}):
        procurement.lock_round(db, plan, sku)
    candidate_ids = [candidate[0] for candidate in candidates]
    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.status != "待运营确认":
        raise ValueError(_already_reviewed_msg(unit))
    if not review_round_is_current(db, unit, round_token):
        raise ValueError(STALE_REVIEW_MSG)
    
    reconfirm = bool(approve) and reconfirm_note(db, unit) is not None

    unit.review_user_id, unit.review_user_name = _who(user)
    unit.review_at = datetime.now()

    
    
    
    
    
    siblings = []
    _sku = (unit.target_sku or "").strip()
    if _sku:
        siblings = (
            db.query(WarehouseQcUnit)
            .filter(WarehouseQcUnit.target_sku == _sku,
                    WarehouseQcUnit.status == "待运营确认",
                    WarehouseQcUnit.id != unit.id,
                    WarehouseQcUnit.id.in_(candidate_ids),
                    ~WarehouseQcUnit.id.in_(db.query(WarehouseQcItem.unit_id).filter(
                        WarehouseQcItem.unit_id.isnot(None),
                        WarehouseQcItem.status == "挂起")))
            
            .with_for_update()
            .populate_existing()
            .order_by(WarehouseQcUnit.id)
            .all()
        )

    def _settle_approved(u):
        _settle_unit_approved(db, u, unit.review_at)

    if approve:
        _settle_approved(unit)
        _queue_review_lingxing(unit, unit.review_at)
        for sib in siblings:
            
            
            sib.review_user_id, sib.review_user_name = _who(user)
            sib.review_at = unit.review_at
            _settle_approved(sib)
    else:
        txt = (reason or "").strip()
        if not txt:
            raise ValueError("驳回必须填原因 —— 质检员要照着它回现场重做")
        unit.review_reason = txt
        unit.status = "运营驳回"
        for sib in siblings:
            
            
            sib.review_user_id, sib.review_user_name = _who(user)
            sib.review_at = unit.review_at
            sib.review_reason = txt
            sib.status = "运营驳回"
        db.flush()

    
    
    
    action = "approve" if approve else "reject"
    evt_reason = None if approve else unit.review_reason
    _record_review_event(db, unit, action=action, user=user, via=via,
                         at=unit.review_at, reason=evt_reason)
    for sib in siblings:
        _record_review_event(db, sib, action=action, user=user, via=via,
                             at=unit.review_at, reason=evt_reason, sibling_of=unit.id)

    from purchase_warehouse.urgency.progress_service import safe_capture
    for settled in [unit, *siblings]:
        safe_capture(db, "qc", settled, review=True)

    got = _unit_brief(unit)
    
    got["settled_siblings"] = [x.id for x in siblings]
    got["reconfirm"] = reconfirm
    return got


def withdraw_review(db: Session, unit_id: int, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.status == "质检完成":
        raise ValueError("已确认通过，不可撤回")
    if unit.status != "待运营确认":
        raise ValueError(f"当前为「{unit.status}」，无需撤回")
    sku = (unit.target_sku or "").strip()
    if sku:
        others = (
            db.query(WarehouseQcUnit)
            .filter(WarehouseQcUnit.target_sku == sku,
                    WarehouseQcUnit.status == "待运营确认",
                    WarehouseQcUnit.id != unit.id)
            .count()
        )
        if others:
            raise ValueError(f"该 SKU 另有 {others} 单待运营确认，无法撤回，请联系运营驳回")

    at = datetime.now()
    card_ids = _sent_card_ids(unit)
    old_round = review_round(unit)
    unit.status = "质检中"
    unit.qc_at = None
    if not _record_review_event(db, unit, action="withdraw", user=user, via="web", at=at):
        raise ValueError("撤回未能记录，请稍后重试")
    _deactivate_review_msg(db, unit)
    db.flush()
    sync_unit_hold(db, unit.id)

    logger.info("event=qc.review.withdraw unit=%s sku=%s by=%s round=%s cards=%d",
                unit.id, unit.target_sku, _who(user)[1], old_round, len(card_ids))
    got = _unit_brief(unit)
    got["card_message_ids"] = card_ids
    return got


def _deactivate_review_msg(db: Session, unit) -> None:
    """把发给运营的那条「待确认」站内信下线。跨模块写,SAVEPOINT + fail-soft:
    收件箱里多挂一条旧链接,不值得让质检撤不回来。"""
    mid = getattr(unit, "review_msg_id", None)
    if not mid:
        return
    try:
        with db.begin_nested():
            from messages.models import Message

            row = db.get(Message, mid)
            if row is not None and row.is_active:
                row.is_active = False
                db.flush()
    except Exception as exc:                       # noqa: BLE001
        logger.warning("qc.review.withdraw.msg_deactivate_failed unit=%s msg=%s: %s",
                       getattr(unit, "id", None), mid, exc)


def reopen_for_reconfirm(db: Session, unit_id: int, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if unit.status != "质检完成":
        raise ValueError(f"当前为「{unit.status}」，无需重新确认")
    if not unit.is_new_product:
        raise ValueError("非新品无需重新确认，可直接修改尺寸重量")
    if unit.board_no:
        board = (db.query(WarehouseBoard)
                 .filter(WarehouseBoard.board_no == unit.board_no).one_or_none())
        
        if board is None or board.status == "装载中":
            raise ValueError("已上板，请先在「收板」页下板后再修改")
        raise ValueError("已封板或已入库，不可修改")
    if unit.board_loaded_at is not None:
        
        raise ValueError("已封板或已入库，不可修改")
    if _unit_inbounded(db, unit):
        
        raise ValueError("已封板或已入库，不可修改")

    at = datetime.now()
    prev = "上次确认：" + _spec_text(unit)
    card_ids = _sent_card_ids(unit)
    unit.status = "质检中"
    unit.qc_at = None
    unit.label_printed_at = None
    unit.label_printed_by_name = None
    unit.review_user_id = None
    unit.review_user_name = None
    unit.review_at = None
    unit.review_reason = None
    unit.review_offline_by_name = None
    unit.review_offline_note = None
    if not _record_review_event(db, unit, action="reopen", user=user, via="web", at=at,
                                reason=prev):
        raise ValueError("修改未能记录，请稍后重试")
    db.flush()
    sync_unit_hold(db, unit.id)

    logger.info("event=qc.review.reopen unit=%s sku=%s by=%s prev=%r cards=%d",
                unit.id, unit.target_sku, _who(user)[1], prev, len(card_ids))
    got = _unit_brief(unit)
    got["prev_confirmed"] = prev
    got["card_message_ids"] = card_ids
    return got





















def pending_review_sibling(db: Session, unit):
    """同一个交付 SKU 下,**另一个**正在等运营确认的单元。没有则 None。

    只看「待运营确认」——已经通过的那批走的是 `unit_reuse`(领星已有档案),
    被驳回的不算(那一单要重做,它自己还没定论)。
    """
    from .models import WarehouseQcUnit

    sku = (getattr(unit, "target_sku", "") or "").strip()
    if not sku:
        return None
    return (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.target_sku == sku,
                WarehouseQcUnit.status == "待运营确认",
                WarehouseQcUnit.id != unit.id)
        .order_by(WarehouseQcUnit.id)
        .first()
    )


def sibling_draft(db: Session, unit) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sib = pending_review_sibling(db, unit)
    if sib is None:
        return None

    def _f(v):
        return float(v) if v is not None else None

    return {
        "from_unit_id": sib.id,
        "from_plan_sn": sib.plan_sn,
        "qc_user_name": sib.qc_user_name,
        "qc_at": sib.qc_at.isoformat() if sib.qc_at else None,
        "length_cm": _f(sib.length_cm),
        "width_cm": _f(sib.width_cm),
        "height_cm": _f(sib.height_cm),
        "weight_g": _f(sib.weight_g),
        "package_material": sib.package_material,
        "package_material_qty": sib.package_material_qty,
        "package_method": sib.package_method,
        "package_spec": sib.package_spec,
        "assembly_note": sib.assembly_note,
        
        
        "package_materials": list(sib.package_materials_json or []),
        "special_packings": list(sib.special_packings_json or []),
        "special_cases": list(sib.special_cases_json or []),
        "grade": sib.grade,
        "sample_photos": list(sib.sample_photos_json or []),
    }


def _spec_differs(a, b) -> List[str]:
    """两个单元的**关键规格**差在哪。返回中文字段名列表,一致则空。

    只比会写进领星的那几项 —— 包材/打包方式不同不影响领星档案,
    拦下来只会让现场烦。
    """
    out = []
    for label, ga, gb in (
        ("长", a.length_cm, b.length_cm),
        ("宽", a.width_cm, b.width_cm),
        ("高", a.height_cm, b.height_cm),
        ("毛重", a.weight_g, b.weight_g),
    ):
        if (ga is None) != (gb is None):
            out.append(label)
        elif ga is not None and float(ga) != float(gb):
            out.append(label)
    return out


def _assert_required_measures(unit) -> None:
    """正式提交须有四项有效数值；暂存仍可不完整。"""
    from decimal import InvalidOperation

    invalid = []
    for key, label in _SPEC_EDIT_FIELDS:
        value = getattr(unit, key, None)
        try:
            number = Decimal(str(value))
            valid = number.is_finite() and number > 0
        except (InvalidOperation, TypeError, ValueError):
            valid = False
        if not valid:
            invalid.append(label)
    if invalid:
        raise ValueError(
            "请填写有效的包装后尺寸重量：" + "、".join(invalid) + "，均须大于 0"
        )


def submit_unit(db: Session, unit_id: int, user, quantity_batch=None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit
    from . import quantity_batches

    if quantity_batch is not None:
        quantity_batches.lock_request(db, str(quantity_batch.request_id))

    
    from purchase_warehouse.receiving.models import WarehousePackage
    package_ids = sorted({r.package_id for r in quantity_batches._items(db, unit_id) if r.package_id})
    if package_ids:
        list(db.query(WarehousePackage).filter(WarehousePackage.id.in_(package_ids))
             .order_by(WarehousePackage.id).with_for_update())

    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    _assert_not_terminated(unit)
    if unit.status == "挂起":
        raise ValueError("该单元已挂起,请先恢复再提交")
    if unit.status in ("质检完成", "待运营确认"):
        quantity_batches.validate_repeat(db, unit_id, quantity_batch)
        got = _unit_brief(unit)
        if quantity_batch is not None:
            got["quantity_replayed"] = True
        return got                                  
    from .quantity_operations import assert_active_work
    assert_active_work(db, unit.id)

    arrival_scope.submission(db, unit)
    _assert_has_process_plan(db, unit)
    _assert_children_all_arrived(db, unit)

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .order_by(WarehouseQcItem.item_id)
        .all()
    )
    if not rows:
        raise ValueError("该单元下还没有任何货品明细")
    held = [r.sku for r in rows if r.status == "挂起"]
    if held:
        
        
        
        raise ValueError(
            "这批里还有挂起未处理的货:" + "、".join(str(x) for x in held if x)
            + " —— 等运营在异常处理台处理完、恢复之后再提交。"
        )
    _assert_required_measures(unit)
    quantity_batches.record_submission(db, unit, quantity_batch, user)
    now = datetime.now()            
    unit.qc_user_id, unit.qc_user_name = _who(user)
    _stamp_start(unit, user)
    
    
    unit.submitted_by_id, unit.submitted_by_name = _who(user)

    
    
    unit.is_new_product = resolve_is_new(db, unit)
    if unit.is_new_product:
        
        sib = pending_review_sibling(db, unit)
        if sib is not None:
            diff = _spec_differs(unit, sib)
            if diff:
                
                
                
                
                raise ValueError(
                    f"这个 SKU（{unit.target_sku}）已经有一单在等运营确认了"
                    f"（{sib.plan_sn or '-'}，{sib.qc_user_name or '?'} 做的），"
                    f"而你填的 {'、'.join(diff)} 跟那一单不一样。"
                    "确认的粒度是 SKU —— 同一个 SKU 只能有一套尺寸毛重。"
                    "要么改成跟那一单一致，要么先跟他对一下是谁量错了。"
                )
            
            unit.status = "待运营确认"
            unit.qc_at = now
            unit.review_msg_id = None       
            
            if sib.product_developer:
                unit.product_developer = sib.product_developer
            db.flush()
            from purchase_warehouse.urgency.progress_service import safe_capture
            safe_capture(db, "qc", unit)
            got = _unit_brief(unit)
            got["review_follows_unit_id"] = sib.id
            return got
        unit.status = "待运营确认"
        unit.qc_at = now            
        db.flush()
        
        
        from purchase_warehouse.urgency.progress_service import safe_capture
        safe_capture(db, "qc", unit)
        return _unit_brief(unit)

    unit.status = "质检完成"
    unit.qc_at = now
    for r in rows:
        if r.status != "质检完成":
            r.status = "质检完成"
            r.qc_user_id, r.qc_user_name = _who(user)
            r.qc_at = now
    db.flush()

    
    
    
    for r in rows:
        mark_resupply_done(db, r)
    for pid in sorted({r.package_id for r in rows if r.package_id}):
        sync_package_status(db, pid)

    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "qc", unit)
    return _unit_brief(unit)


def submit_item(db: Session, qc_item_id: int, user) -> Dict[str, Any]:
    """提交单行点数。**保留给补录/单件修正**,主流程走 `submit_unit`。

    幂等:已完成再提交不报错、不改 qc_at。
    """
    row = _lock_item_for_edit(db, qc_item_id)
    if row.status == "挂起":
        raise ValueError("该行已挂起,请先恢复再提交")
    if row.status == "质检完成":
        return _item_brief(row)                     
    if row.quantity_actual is None:
        raise ValueError("请先录入实收数量")

    row.qc_user_id, row.qc_user_name = _who(user)
    row.status = "质检完成"
    row.qc_at = datetime.now()
    db.flush()
    mark_resupply_done(db, row)
    sync_package_status(db, row.package_id)
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "item_completed", row)
    return _item_brief(row)












def set_board_status(db: Session, board_no: str, status: str) -> WarehouseBoard:
    """缝 2 的**唯一写入口**。质检只能写 QC_WRITABLE_BOARD_STATUSES 里那两个值。

    把契约做成代码,而不是靠注释和记性 —— 越界说明这段代码把别人的活干了。
    """
    if status not in QC_WRITABLE_BOARD_STATUSES:
        raise ValueError(
            f"质检侧不可写 board status「{status}」;"
            f"允许的值:{'/'.join(QC_WRITABLE_BOARD_STATUSES)}"
        )
    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == board_no)
        .one_or_none()
    )
    if board is None:
        raise ValueError("周转板不存在")
    board.status = status
    db.flush()
    return board


def upsert_board(db: Session, board_no: str) -> WarehouseBoard:
    """板号是现场码,扫到/输入即建;已存在则原样返回。

    ⚠️ **不要在这里改已有板的 status** —— 会把 048 写的「组装中」覆盖回「装载中」。
    """
    no = (board_no or "").strip()
    if not no:
        raise ValueError("周转板号不能为空")
    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == no)
        
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )
    if board is None:
        board = WarehouseBoard(board_no=no, status="装载中")
        db.add(board)
        db.flush()
    return board


def _empty_board_for_management(db: Session, board_id: int) -> WarehouseBoard:
    from .models import WarehouseQcUnit

    board = (
        db.query(WarehouseBoard).filter(WarehouseBoard.id == board_id)
        .with_for_update().populate_existing().one_or_none()
    )
    if board is None:
        raise ValueError("周转板不存在，请刷新列表")
    if board.status != "装载中":
        raise ValueError(f"周转板当前为「{board.status}」，请先完成当前流程，再改名或删除")
    
    count = len(db.query(WarehouseQcUnit.id).filter(
        WarehouseQcUnit.board_no == board.board_no,
    ).with_for_update().all())
    if count:
        raise ValueError(f"板上还有 {count} 条质检记录，请先在「收板」页下板，再改名或删除")
    return board


def rename_board(db: Session, board_id: int, board_no: str) -> Dict[str, Any]:
    """仅改空闲板的现场码；入出库及组装历史始终保留当时的板号。"""
    from purchase_warehouse.assembly.service import retire_empty_board

    no = (board_no or "").strip()
    if not no or len(no) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in no):
        raise ValueError("板号须为 1–64 个字符，不能包含换行或控制字符")
    board = _empty_board_for_management(db, board_id)
    old = board.board_no
    if no != old:
        if db.query(WarehouseBoard.id).filter(WarehouseBoard.board_no == no).first():
            raise ValueError("板号已存在，请使用其他板号")
        retire_empty_board(db, old)
        board.board_no = no
        db.flush()
    return {"id": board.id, "board_no": board.board_no, "previous_board_no": old,
            "status": board.status, "unit_count": 0}


def delete_board(db: Session, board_id: int) -> Dict[str, Any]:
    """只移除空闲板名录，不删除货物、入出库记录或组装历史。"""
    from purchase_warehouse.assembly.service import retire_empty_board

    board = _empty_board_for_management(db, board_id)
    retire_empty_board(db, board.board_no)
    result = {"id": board.id, "board_no": board.board_no}
    db.delete(board)
    db.flush()
    return result


def load_unit_to_board(
    db: Session, unit_id: int, board_no: str, user=None
) -> Dict[str, Any]:
    """把一个**质检单元**放上周转板。

    上板的粒度是单元不是子件:组合品的几个子件是一起装成一套交给组装的,
    分开上板没有意义(设计 §3.1)。

    两条前置:
      - 单元必须**质检完成** —— 没质检完的货上板,组装会照着不存在的规格做
      - board 必须**装载中**  —— 已封板的不能再塞,组装可能已经在做了
    """
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    from .quantity_operations import assert_active_work
    assert_active_work(db, unit.id)
    _assert_has_process_plan(db, unit)
    _assert_children_all_arrived(db, unit)
    if unit.status != "质检完成":
        raise ValueError(f"该单元状态「{unit.status}」,质检完成后才能上板")

    
    
    
    
    
    
    
    
    if unit.board_no and unit.board_no != board_no.strip():
        raise ValueError(
            f"该单元已经在周转板「{unit.board_no}」上了,不能直接改挂到「{board_no.strip()}」。"
            "要挪板请先确认那块板还没封 —— 封了的话组装正照着它找货。"
        )

    board = upsert_board(db, board_no)
    if board.status != "装载中":
        raise ValueError(f"周转板当前状态「{board.status}」,只有装载中的板可以上货")

    
    if unit.board_no != board.board_no:
        unit.board_no = board.board_no
        unit.board_loaded_by, unit.board_loaded_by_name = _who(user)
        unit.board_loaded_at = datetime.now()
    db.flush()
    return _unit_brief(unit)


def unload_unit_from_board(db: Session, unit_id: int, user=None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    if not unit.board_no:
        raise ValueError("该单元本来就不在任何周转板上")

    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == unit.board_no)
        .one_or_none()
    )
    if board is not None and board.status != "装载中":
        raise ValueError(
            f"周转板「{unit.board_no}」已是「{board.status}」,不能再下板 —— "
            "组装可能正照着组装单找这件货,要挪请先跟组装那边对齐。"
        )

    _, unit.board_unloaded_by_name = _who(user)
    unit.board_unloaded_at = datetime.now()
    unit.board_no = None
    unit.board_loaded_at = None
    unit.board_loaded_by = None
    unit.board_loaded_by_name = None
    db.flush()
    return _unit_brief(unit)


def list_loading_boards(db: Session, limit: int = 8) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    boards = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.status == "装载中")
        .order_by(WarehouseBoard.id.desc())
        .limit(max(1, min(int(limit or 8), 50)))
        .all()
    )
    if not boards:
        return []
    nos = [b.board_no for b in boards]
    counts = dict(
        db.query(WarehouseQcUnit.board_no, func.count(WarehouseQcUnit.id))
        .filter(WarehouseQcUnit.board_no.in_(nos))
        .group_by(WarehouseQcUnit.board_no)
        .all()
    )
    return [
        {
            "board_no": b.board_no,
            "status": b.status,
            "count": int(counts.get(b.board_no, 0) or 0),
            "created_at": b.created_at.isoformat() if b.created_at else None,
        }
        for b in boards
    ]


def list_all_boards(db: Session) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    boards = db.query(WarehouseBoard).order_by(WarehouseBoard.board_no).all()
    if not boards:
        return []

    from .models import WarehouseQcUnit

    nos = [b.board_no for b in boards]
    counts: Dict[str, int] = {}
    for no, n in (
        db.query(WarehouseQcUnit.board_no, func.count(WarehouseQcUnit.id))
        .filter(WarehouseQcUnit.board_no.in_(nos))
        .group_by(WarehouseQcUnit.board_no)
        .all()
    ):
        counts[no] = int(n or 0)

    def _iso(v):
        return v.isoformat() if v else None

    return [
        {
            "id": b.id,
            "board_no": b.board_no,
            "status": b.status,
            "unit_count": counts.get(b.board_no, 0),
            "closed_by_name": b.closed_by_name,
            "closed_at": _iso(b.closed_at),
            "reopened_by_name": b.reopened_by_name,
            "reopened_at": _iso(b.reopened_at),
            "sheet_printed_at": _iso(b.sheet_printed_at),
            "created_at": _iso(b.created_at),
        }
        for b in boards
    ]


def close_board(db: Session, board_no: str, user) -> Dict[str, Any]:
    """封板 → 待组装。板一封,组装那边就能扫码开工了。

    🔴 **两条前置缺一不可**:

    ① `board.status == "装载中"` —— **防倒退**。取值域不重叠只防「写错别人的值」,
       防不了「把别人写的值改回去」:板已被组装扫码开工(组装中)后,质检员在手机上
       多点一次封板,若不校验就会静默退回「待组装」,而组装页的状态是从 048 自己的
       事件表推导的、现场完全无感。「待组装」是质检域内的合法值,白名单拦不住它。
    ② 板上至少 1 个 item —— 空板封了,组装那边会拿到一块没货的板。
    """
    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == (board_no or "").strip())
        .one_or_none()
    )
    if board is None:
        raise ValueError("周转板不存在")
    if board.status != "装载中":
        raise ValueError(f"周转板当前状态「{board.status}」不可封板")

    from .models import WarehouseQcUnit

    units = (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.board_no == board.board_no)
        .order_by(WarehouseQcUnit.id)
        .all()
    )
    if not units:
        raise ValueError("空板不能封板,请至少上一件货")

    board.closed_by, board.closed_by_name = _who(user)
    board.closed_at = datetime.now()
    set_board_status(db, board.board_no, "待组装")
    return _board_brief(board, units, db)


def reopen_board(db: Session, board_no: str, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == (board_no or "").strip())
        .one_or_none()
    )
    if board is None:
        raise ValueError("周转板不存在")

    from .models import WarehouseQcUnit

    units = (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.board_no == board.board_no)
        .order_by(WarehouseQcUnit.id)
        .all()
    )

    if board.status == "装载中":
        return _board_brief(board, units, db)          
    if board.status == "组装中":
        raise ValueError("组装已经开工,不能解封。要改先找组装那边")
    if board.status == "组装完成":
        raise ValueError(
            "这块板已经组装完成,货不在板上了,解封没意义。"
            "等入库把板上的货全部入完,板号会自动释放"
        )
    if board.status != "待组装":
        raise ValueError(f"周转板当前状态「{board.status}」不可解封")

    uid, name = _who(user)
    board.reopened_by, board.reopened_by_name = uid, name
    board.reopened_at = datetime.now()
    board.closed_by = board.closed_by_name = board.closed_at = None
    had_sheet = board.sheet_printed_at
    board.sheet_printed_at = board.sheet_printed_by_name = None
    set_board_status(db, board.board_no, "装载中")
    logger.info(
        "event=qc.board.reopen board=%s by=%s units=%d sheet_printed_was=%s",
        board.board_no, name, len(units), had_sheet)
    return _board_brief(board, units, db)


def on_unit_inbound(db: Session, unit_id) -> None:
    """See the collaboration README for environment and data scope."""
    if not unit_id:
        return

    from .models import WarehouseQcUnit
    
    
    from purchase_warehouse.inbound.models import WarehouseInboundRecord

    unit = db.get(WarehouseQcUnit, int(unit_id))
    board_no = (getattr(unit, "board_no", None) or "").strip() if unit else ""
    if not board_no:
        return                      

    units = (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.board_no == board_no)
        .all()
    )
    if not units:
        return

    ids = [u.id for u in units]
    
    
    
    
    
    try:
        inbounded = {
            r[0] for r in db.query(WarehouseInboundRecord.unit_id)
            .filter(WarehouseInboundRecord.unit_id.in_(ids))
            .distinct()
            .all()
        }
    except Exception:                       # noqa: BLE001
        logger.exception("qc.board.emptied.inbound_read_failed board=%s ids=%s",
                         board_no, ids)
        return
    left = [u.id for u in units if u.id not in inbounded]
    if left:
        
        
        return

    stamp = datetime.now()
    for u in units:
        u.board_no = None
        u.board_unloaded_at = stamp
        u.board_unloaded_by_name = "入库自动腾空"

    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == board_no)
        .one_or_none()
    )
    if board is None:
        
        logger.warning("qc.board.emptied.no_board board=%s units=%s", board_no, ids)
        return

    board.closed_by = board.closed_by_name = board.closed_at = None
    board.reopened_by = board.reopened_by_name = board.reopened_at = None
    board.sheet_printed_at = board.sheet_printed_by_name = None
    was = board.status
    set_board_status(db, board_no, "装载中")
    logger.info("event=qc.board.emptied board=%s was=%s units=%d ids=%s",
                board_no, was, len(units), ids)


def _sheet_po_lines(rows) -> List[str]:
    
    actual = [row for row in rows if arrival_scope.worked(row)]
    po_values = {(row.order_sn or "").strip() for row in (actual or rows)}
    orders = sorted(po_values - {""})
    if not orders:
        return ["采购单号未记录，待核对"]
    lines = [f"采购单号 {orders[0]}", *orders[1:]]
    if "" in po_values:
        lines.append("另有采购单号未记录，待核对")
    return lines


def _board_brief(board: WarehouseBoard, units, db: Optional[Session] = None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sets: Dict[int, Optional[int]] = {}
    expected: Dict[int, Optional[int]] = {}
    by_unit: Dict[int, List[Any]] = {}
    from .quantity_batches import handoff_for_units
    handoff = handoff_for_units(db, units) if db is not None else {}
    if db is not None and units:
        rows = (
            db.query(WarehouseQcItem)
            .filter(WarehouseQcItem.unit_id.in_([u.id for u in units]))
            .all()
        )
        for r in rows:
            by_unit.setdefault(r.unit_id, []).append(r)
        from .resupply_work import effective_children_for_units
        projected = effective_children_for_units(db, units)
        for u in units:
            
            sets[u.id] = sets_available(by_unit.get(u.id, []), projected[u.id])
            
            
            
            
            expected[u.id] = sets_expected(by_unit.get(u.id, []), u.combo_children_json,
                                           kind=u.kind, plan_sn=u.plan_sn)

    def _one(u):
        got = _unit_brief(u)
        got["sets_available"] = sets.get(u.id)
        got["sets_expected"] = expected.get(u.id)
        got["batch_handoff"] = handoff.get(u.id)
        got["sheet_po_lines"] = _sheet_po_lines(by_unit.get(u.id, [])) if u.kind == "single" else []
        return got

    return {
        "board": {
            "id": board.id,
            "board_no": board.board_no,
            "status": board.status,
            "closed_by": board.closed_by,
            "closed_by_name": board.closed_by_name,
            "closed_at": board.closed_at.isoformat() if board.closed_at else None,
        },
        
        "units": [_one(u) for u in units],
    }


def get_board(db: Session, board_no: str) -> Dict[str, Any]:
    """板 + 板上的货 —— 封板确认页与面单打印用。"""
    board = (
        db.query(WarehouseBoard)
        .filter(WarehouseBoard.board_no == (board_no or "").strip())
        .one_or_none()
    )
    if board is None:
        raise ValueError("周转板不存在")
    from .models import WarehouseQcUnit

    units = (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.board_no == board.board_no)
        .order_by(WarehouseQcUnit.id)
        .all()
    )
    return _board_brief(board, units, db)


def get_item(db: Session, qc_item_id: int) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    row = db.get(WarehouseQcItem, qc_item_id)
    if row is None:
        raise ValueError("质检记录不存在")
    unit = db.get(WarehouseQcUnit, row.unit_id) if row.unit_id else None
    if unit is None:
        return _item_brief(row)
    return _item_brief(row, unit_status=unit.status, unit_board_no=unit.board_no,
                       unit_kind=unit.kind, unit_target_sku=unit.target_sku)















def exception_assignees(db: Session, unit_id: int, q: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from auth.models import User as PortalUser

    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")

    wanted = [
        ("ops", (unit.plan_creator or "").strip(), "采购计划发起人"),
        ("purchase", (unit.plan_purchaser or "").strip(), "采购员"),
    ]
    names = [n for _, n, _ in wanted if n]
    found = {}
    if names:
        
        for uid, fname, uname in (
            db.query(PortalUser.id, PortalUser.full_name, PortalUser.username)
            .filter(PortalUser.is_active.is_(True))
            .filter((PortalUser.full_name.in_(names))
                    | (PortalUser.username.in_(names)))
            .order_by(PortalUser.id).all()
        ):
            for key in (fname, uname):
                if key and key.strip() and key.strip() not in found:
                    found[key.strip()] = (uid, fname or uname)

    suggested = []
    for role, name, source in wanted:
        hit = found.get(name) if name else None
        if hit is None:
            continue
        suggested.append({"user_id": hit[0], "name": hit[1],
                          "role": role, "from": source})

    matches = []
    kw = (q or "").strip()
    if kw:
        picked = {s["user_id"] for s in suggested}
        like = "%%%s%%" % kw
        rows = (db.query(PortalUser.id, PortalUser.full_name, PortalUser.username)
                .filter(PortalUser.is_active.is_(True))
                .filter(PortalUser.full_name.ilike(like)
                        | PortalUser.username.ilike(like))
                .order_by(PortalUser.id).limit(20).all())
        matches = [{"user_id": uid, "name": fname or uname}
                   for uid, fname, uname in rows if uid not in picked]

    return {"suggested": suggested, "matches": matches}





_MAX_DETAIL_APPENDS = 5
_DETAIL_ELIDED = "（更早的追加已省略）"


def _append_detail(existing, add: str) -> str:
    """See the collaboration README for environment and data scope."""
    lines = [x for x in (existing or "").split("\n") if x.strip()]
    
    
    
    lines = [x for x in lines if x != _DETAIL_ELIDED]
    cut = next((i for i, x in enumerate(lines) if x.startswith("[")), len(lines))
    head, appends = lines[:cut], lines[cut:] + [add]
    if len(appends) > _MAX_DETAIL_APPENDS:
        appends = [_DETAIL_ELIDED] + appends[-_MAX_DETAIL_APPENDS:]
    return "\n".join(head + appends)


def report_exception(
    db: Session, qc_item_id: int, payload: Dict[str, Any], user, *, notify: bool = True
) -> Optional[Dict[str, Any]]:
    if payload.get("request_id"):
        from purchase_warehouse.exception_center.workflow import report_exception as report
        return report(db, qc_item_id, payload, user, notify=notify)
    return _report_exception(db, qc_item_id, payload, user, notify=notify)


def _report_exception(
    db: Session, qc_item_id: int, payload: Dict[str, Any], user, *, notify=True, new_source_fact=False
) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    row = _lock_item_for_edit(db, qc_item_id)

    kind = payload.get("kind")
    if kind not in ("数量", "质量不良", "错货"):
        raise ValueError("异常类型只能是「数量」「质量不良」「错货」")

    owner_user_id = payload.get("owner_user_id")
    if not owner_user_id:
        
        
        raise ValueError("必须指定负责人")

    expected = int(row.quantity_expected or 0)
    if kind == "数量":
        counted = payload.get("quantity_counted")
        if counted is None:
            raise ValueError("请填实际数出来多少件")
        counted = int(counted)
        if counted < 0:
            raise ValueError("实际件数不能是负数")
        if counted == expected:
            raise ValueError("数量对得上（%d 件），没有异常可报" % expected)
        exception_type = "少货" if counted < expected else "多货"
        qty = abs(expected - counted)
        
        
        auto_detail = "整单采购 %d 件，实际数出 %d 件" % (expected, counted)
    else:
        qty = int(payload.get("quantity_exception") or 0)
        if qty <= 0:
            raise ValueError("异常数量必须大于 0")
        exception_type = kind
        auto_detail = "整单采购 %d 件，报 %s %d 件" % (expected, kind, qty)

    choice = payload.get("choice") or "继续"
    if choice not in ("继续", "挂起"):
        raise ValueError("choice 只能是「继续」或「挂起」")

    detail = (payload.get("exception_detail") or "").strip()
    card_ids = []
    if choice == "挂起":
        from .models import WarehouseQcUnit
        unit = db.get(WarehouseQcUnit, row.unit_id) if row.unit_id else None
        if unit and (unit.status == "质检完成" or unit.board_no or unit.board_loaded_at):
            raise ValueError("货品已完成质检或进入后续流程，请登记异常并从对应环节处理")
        if not detail:
            raise ValueError("暂停等待须填写原因或待确认事项")
        if unit and unit.status == "待运营确认":
            if not _record_review_event(
                db, unit, action="pause", user=user, via="web",
                at=datetime.now(), reason=f"资料确认期间暂停：{detail}",
            ):
                raise ValueError("暂停记录未能保存，请重试")
            card_ids = _sent_card_ids(unit)
    exception_detail = "%s（%s）" % (auto_detail, detail) if detail else auto_detail

    
    row.exception_choice = choice
    if choice == "挂起":
        row.status = "挂起"
        
        sync_unit_hold(db, row.unit_id)

    
    created = None
    info = None
    try:
        with db.begin_nested():          
            from purchase_warehouse.exception_center.schemas import (
                ExceptionCreateRequest,
            )
            from purchase_warehouse.exception_center.service import (
                merge_or_create_exception,
            )

            req = ExceptionCreateRequest(
                source_type="qc",
                source_ref=row.id,          
                sku=row.sku,
                product_name=row.product_name,
                order_sn=row.order_sn,
                item_id=row.item_id,        
                quantity_exception=qty,     
                exception_type=exception_type,
                exception_detail=exception_detail,
                photos=list(payload.get("photos") or []),
                owner_role=payload.get("owner_role") or "ops",
                owner_user_id=owner_user_id,
                owner_name=payload.get("owner_name"),
            )
            
            
            
            
            exc, info = merge_or_create_exception(db, req, user, new_source_fact=new_source_fact)
            db.flush()
            row.exception_id = exc.id
            row.exception_quantity = qty if kind != "数量" else None
            created = {"exception_id": exc.id, "existing": info["existing"],
                       "owner_user_id": exc.owner_user_id, "owner_name": exc.owner_name,
                       "owner_ignored": info["owner_ignored"],
                       "quantity_exception": exc.quantity_exception,
                       "card_message_ids": card_ids, "message": None}
    except Exception as exc_err:  # noqa: BLE001
        print(f"[pw-qc] 异常台建单跳过(选择已记录,不影响质检): {exc_err}")
        return None

    
    
    
    
    if created and notify:
        try:
            with db.begin_nested():
                from purchase_warehouse.exception_center.service import (
                    notify_after_merge,
                )

                created["message"] = notify_after_merge(
                    db, db.get(_ExceptionModel(), created["exception_id"]), info,
                    exception_type=exception_type, quantity=qty,
                    operator_id=getattr(user, "id", None),
                )
        except Exception as exc_err:  # noqa: BLE001
            print(f"[pw-qc] 异常通知跳过(单已建好,不影响质检): {exc_err}")

    db.flush()
    return created


def sync_unit_hold(db: Session, unit_id) -> None:
    """任一子件暂停就阻止整套放行；恢复后重新提交，不自动沿用旧确认。"""
    if not unit_id:
        return
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None or unit.status in ("质检完成", "已终止"):
        return
    held = db.query(WarehouseQcItem.id).filter(
        WarehouseQcItem.unit_id == unit_id, WarehouseQcItem.status == "挂起"
    ).first() is not None
    if held and unit.status == "待运营确认":
        _deactivate_review_msg(db, unit)
        unit.qc_at = None
    target = "挂起" if held else ("质检中" if unit.status == "挂起" else unit.status)
    if unit.status != target:
        unit.status = target
        db.flush()


def _ExceptionModel():
    from purchase_warehouse.exception_center.models import WarehouseException

    return WarehouseException


def resume_item(db: Session, qc_item_id: int, user) -> Dict[str, Any]:
    """挂起 → 质检中。运营在异常处理台处理完之后走这条。

    `exception_choice` **不清空** —— 它是「当时选了什么」的历史痕迹,
    当前状态永远看 status。
    """
    row = _lock_item_for_edit(db, qc_item_id)
    if row.status != "挂起":
        raise ValueError(f"该行状态「{row.status}」,不是挂起,无需恢复")
    row.status = "质检中"
    row.qc_user_id, row.qc_user_name = _who(user)
    db.flush()
    
    sync_unit_hold(db, row.unit_id)
    return _item_brief(row)


def mark_resupply_done(db: Session, row) -> Optional[Dict[str, Any]]:
    """缝 4:补发件质检通过 → 打 resupply_done,原异常才能关闭(设计 §4.4)。

    走不通的路(不要试):PUT /exception-center/resolutions/{rid} 的门禁是
    「被指派人 or admin」,质检员两者都不是;而放宽那个门禁会同时放宽整条 update
    路径(它用 model_dump(exclude_unset=True) 通配赋值,退货决策/退款金额都能改)。
    所以这里只改 resupply_done 这**一个**字段,再调异常台自己的状态推导保持一致。

    ⚠️ 状态推导必须调 exception_center.service.sync_resolution_status ——
       自己拼「已了结」会和异常台的规则漂移。
    ⚠️ **整段包 SAVEPOINT**:它同时读收货表和异常台两张表,任何一张不在/结构不符,
       在 PG 上都会把主事务打成 aborted,质检刚落的数据随后被 commit 静默丢掉。
    """
    if not (row and getattr(row, "package_id", None)):
        return None
    try:
        with db.begin_nested():          
            from purchase_warehouse.exception_center.models import (
                WarehouseExceptionResolution,
            )
            from purchase_warehouse.exception_center.service import (
                sync_resolution_status,
            )
            from purchase_warehouse.receiving.models import WarehousePackage

            pkg = db.get(WarehousePackage, row.package_id)
            if pkg is None or not pkg.is_resupply or not pkg.resolution_id:
                return None                       
            from purchase_warehouse.exception_center.handoffs import lock_resolution
            try:
                _, res, _ = lock_resolution(db, pkg.resolution_id)
            except LookupError:
                return None
            from purchase_warehouse.exception_center.resupply_logistics import managed
            from .resupply_work import explicit_work_enabled
            if managed(res) or explicit_work_enabled(db):
                return None  
            if res.resupply_done:
                return None                       
            res.resupply_done = True
            db.flush()
            sync_resolution_status(res)      
            db.flush()
            return {"resolution_id": res.id, "resupply_done": True}
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 补发闭环跳过(不影响质检): {exc}")
        return None



























LINGXING_AUTO_RETRY_GAPS_MIN = (15, 30, 60, 180, 360)
LINGXING_AUTO_RETRY_MAX = len(LINGXING_AUTO_RETRY_GAPS_MIN)
LINGXING_AUTO_MARK = "auto_v"


def _lx_time(v) -> Optional[datetime]:
    """lingxing_json 里的时间(naive 本地时间的 ISO 串,同 queued_at)→ datetime;缺 / 坏 → None。"""
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def _lx_result(prev: Dict[str, Any], res: Dict[str, Any], *, fp: Optional[str],
               attempts: int, changed: Optional[bool] = None) -> Dict[str, Any]:
    """拼一条要落库的 `lingxing_json` —— push 的每一种结果(成功 / 失败 / 内容未变跳过)都走这里。

    `changed`(这次的内容跟上一条比换没换)不给就按指纹判:两边都有 fp 且不同才算换了;
    缺 fp = 说不清,**不当**换了。换了 → 新的一轮:自动重试次数归零、content_at 记成现在。
    失败 → 排上下一次自动重试;这一轮已经自动重试满 5 次 → 不再排(只留红)。
    """
    now = datetime.now()
    at = now.isoformat(timespec="seconds")
    if changed is None:
        changed = bool(fp and prev.get("fp") and fp != prev.get("fp"))
    out = dict(res, attempts=attempts, at=at)
    out[LINGXING_AUTO_MARK] = 1
    if fp:
        out["fp"] = fp
    out["content_at"] = at if changed else (prev.get("content_at") or at)
    if out.get("ok") is True or out.get("skipped"):
        return out                          
    n = 0 if changed else int(prev.get("auto_attempts") or 0)
    if n:
        out["auto_attempts"] = n
    if n < LINGXING_AUTO_RETRY_MAX:
        out["next_retry_at"] = (
            now + timedelta(minutes=LINGXING_AUTO_RETRY_GAPS_MIN[n])
        ).isoformat(timespec="seconds")
    return out


def _lingxing_fp(unit) -> str:
    """内容指纹:同 SKU + 同尺寸 + 同图 = 同 fp。用于「内容没变就不重发」。"""
    import hashlib
    import json as _json

    def _f(v):
        return None if v is None else float(v)

    payload = _json.dumps(
        {
            "sku": unit.target_sku,
            "l": _f(unit.length_cm), "w": _f(unit.width_cm),
            "h": _f(unit.height_cm), "g": _f(unit.weight_g),
            "photos": photo_urls(unit.sample_photos_json),
        },
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _sku_already_pushed(db: Session, sku: str, fp: str) -> bool:
    """该**交付 SKU** 是否已有一个单元以相同指纹成功写过领星。是 → 跳过重发。

    🔴 按 target_sku 算,**不是子件 SKU** —— 否则一套组合品会往每个子件的
       产品档案各写一遍,而那些档案上的尺寸本来就不该是整套的尺寸。
    """
    if not (sku and fp):
        return False
    from .models import WarehouseQcUnit

    rows = (
        db.query(WarehouseQcUnit.lingxing_json)
        .filter(
            WarehouseQcUnit.target_sku == sku,
            WarehouseQcUnit.lingxing_json.isnot(None),
        )
        .order_by(WarehouseQcUnit.id.desc())
        .limit(30)
        .all()
    )
    for (blob,) in rows:
        if isinstance(blob, dict) and blob.get("ok") and blob.get("fp") == fp:
            return True
    return False


def push_unit_to_lingxing(db: Session, unit, *, client=None,
                          bed_upload=None, force: bool = False) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx

    prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}

    
    
    
    if unit.status != "质检完成":
        return {
            "ok": False, "skipped": True,
            "msg": f"当前是「{unit.status}」,未到可回写领星的节点"
                   + ("(新品要等运营确认)" if unit.status == "待运营确认" else ""),
        }

    measures = (unit.length_cm, unit.width_cm, unit.height_cm, unit.weight_g)
    skip_reason = None
    if not lx.is_configured():
        skip_reason = "未配置领星凭证,跳过"
    elif (all(v is None for v in measures)
          and not photo_urls(unit.sample_photos_json)
          and not _has_kept_lingxing(unit.sample_photos_json)):
        skip_reason = "没有可同步的尺寸、毛重或照片,跳过"
    if skip_reason:
        unit.lingxing_json = _lx_result(
            prev, {"ok": False, "skipped": True, "msg": skip_reason},
            fp=None, attempts=int(prev.get("attempts") or 0))
        db.flush()
        return dict(unit.lingxing_json)

    
    
    
    if _has_kept_lingxing(unit.sample_photos_json):
        try:
            _rehost_kept_lingxing(unit, lx=lx, bed_upload=bed_upload)
        except Exception as exc:  # noqa: BLE001
            
            
            unit.lingxing_json = _lx_result(
                prev, {"ok": False, "msg": f"领星原图没拉回来,这次没写领星: {exc}"},
                fp=None, attempts=int(prev.get("attempts") or 0) + 1,
                changed=bool(prev.get("fp")))
            db.flush()
            return dict(unit.lingxing_json)

    fp = _lingxing_fp(unit)
    if not force and _sku_already_pushed(db, unit.target_sku, fp):
        unit.lingxing_json = _lx_result(
            prev, {"ok": True, "skipped": True, "msg": "内容未变,已同步(跳过重发)"},
            fp=fp, attempts=int(prev.get("attempts") or 0))
        return dict(unit.lingxing_json)

    attempts = int(prev.get("attempts") or 0) + 1

    def _f(v):
        return None if v is None else float(v)

    try:
        lx.set_product_storage(
            
            
            sku=unit.target_sku,
            length=_f(unit.length_cm),
            width=_f(unit.width_cm),
            height=_f(unit.height_cm),
            
            gross_weight=_f(unit.weight_g),
            qc_image_urls=photo_urls(unit.sample_photos_json),
        )
        res = {"ok": True, "msg": "已同步领星"}
    except Exception as exc:  # noqa: BLE001
        res = {"ok": False, "msg": f"领星同步失败: {exc}"}

    unit.lingxing_json = _lx_result(prev, res, fp=fp, attempts=attempts)
    db.flush()
    return dict(unit.lingxing_json)


def _has_kept_lingxing(photos) -> bool:
    return any(isinstance(p, dict) and p.get("lx_file_id") for p in (photos or []))


def _rehost_kept_lingxing(unit, *, lx, bed_upload=None) -> int:
    """See the collaboration README for environment and data scope."""
    if bed_upload is None:
        from listing.services.image_cos import upload_bytes

        def bed_upload(filename, mime, content):
            return upload_bytes(content,context={'operation':'erp_qc_copy'})

    out: List[Any] = []
    n = 0
    for p in (unit.sample_photos_json or []):
        fid = p.get("lx_file_id") if isinstance(p, dict) else None
        if not fid:
            out.append(p)
            continue
        got = lx.download_file(int(fid))
        if not got or not got.get("bytes"):
            raise RuntimeError(f"领星 {fid} 号图下载失败")
        url = bed_upload(got.get("name") or f"lingxing_{fid}.jpg",
                         got.get("mime") or "image/jpeg", got["bytes"])
        if not url:
            raise RuntimeError(f"领星 {fid} 号图保存失败")
        out.append(url)
        n += 1
    
    unit.sample_photos_json = out
    return n



LINGXING_PENDING_STALE_MIN = 10


def lingxing_state(lj, now: Optional[datetime] = None) -> Optional[str]:
    """把 `lingxing_json` 收成界面要的五态:ok / failed / pending / skipped / None。

    🔴 `pending` 太久也算 **failed** —— 后台任务跑在 web 进程里,服务重启就没了,
       而 `pending` 这个标记会一直留着。不这么判,那一单会永远显示「同步中」,
       谁也不会去重推,尺寸毛重就永远进不了领星。

    `now` 只给自动重试的扫描用(同一轮里按同一个时刻判);不给就是当前时间。
    """
    if not isinstance(lj, dict) or not lj:
        return None
    if lj.get("pending"):
        try:
            t = datetime.fromisoformat(str(lj.get("queued_at")))
        except (TypeError, ValueError):
            return "failed"
        if (now or datetime.now()) - t > timedelta(minutes=LINGXING_PENDING_STALE_MIN):
            return "failed"
        return "pending"
    if lj.get("ok") is True:
        return "ok"
    if lj.get("skipped"):
        return "skipped"
    if lj.get("ok") is False:
        return "failed"
    return None


def lingxing_auto_retries(lj) -> Optional[int]:
    """失败单这一轮已经**自动**重试了几次 —— 台面「待上板」那一行写重试进度用。

    None = 不是失败,或者是上线前的旧失败(没有新代码的标记 auto_v,不会自动重试,
    只能手动「重推领星」,决策 42)。≥ LINGXING_AUTO_RETRY_MAX = 已用尽,只留红。
    """
    if lingxing_state(lj) != "failed" or not lj.get(LINGXING_AUTO_MARK):
        return None
    return int(lj.get("auto_attempts") or 0)







_LX_CONTENT_COLS = ("target_sku", "length_cm", "width_cm", "height_cm", "weight_g")


def _lx_content_now(db: Session, unit_id) -> Optional[tuple]:
    """库里**已提交**的那几列(列查询不走 session 缓存;不 autoflush,本 session 没提交的改动不算)。"""
    from .models import WarehouseQcUnit

    with db.no_autoflush:
        row = (db.query(*[getattr(WarehouseQcUnit, c) for c in _LX_CONTENT_COLS])
               .filter(WarehouseQcUnit.id == unit_id).one_or_none())
    return None if row is None else tuple(row)


def _push_and_settle(db: Session, unit, *, client=None, bed_upload=None,
                     force: bool = False) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    import copy

    
    
    before = copy.deepcopy(tuple(getattr(unit, c) for c in _LX_CONTENT_COLS))
    try:
        res = push_unit_to_lingxing(db, unit, client=client, bed_upload=bed_upload,
                                    force=force)
    except Exception as exc:  # noqa: BLE001
        res = {"ok": False, "msg": f"后台同步领星出错: {exc}"}
        prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
        unit.lingxing_json = _lx_result(
            prev, res, fp=prev.get("fp"), attempts=int(prev.get("attempts") or 0))
        db.flush()
    cur = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
    if cur.get("pending"):
        if res.get("skipped"):
            unit.lingxing_json = {k: v for k, v in {**cur, **res}.items()
                                  if k not in ("pending", "queued_at")}
        else:
            
            unit.lingxing_json = _lx_result(cur, res, fp=cur.get("fp"),
                                            attempts=int(cur.get("attempts") or 0))
    
    if res.get("fp"):
        after = _lx_content_now(db, unit.id)
        if after is not None and after != before:
            prev = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
            unit.lingxing_json = _lx_result(
                prev, {"ok": False, "msg": "同步过程中尺寸或照片已修改，待重新同步领星"},
                fp=None, attempts=int(prev.get("attempts") or 0), changed=True)
            logger.info("event=qc.lingxing.changed_during_push unit=%s", unit.id)
            res = dict(unit.lingxing_json)
    return res


def push_unit_to_lingxing_bg(unit_id: int, *, client=None, bed_upload=None,
                             force: bool = False) -> None:
    """See the collaboration README for environment and data scope."""
    import database

    from .models import WarehouseQcUnit

    SessionLocal = database.SessionLocal  
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        unit = db.get(WarehouseQcUnit, unit_id)
        if unit is None:
            return
        _push_and_settle(db, unit, client=client, bed_upload=bed_upload, force=force)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("qc.lingxing_bg.failed unit=%s: %s", unit_id, exc)
    finally:
        db.close()









_LX_RETRY_SCAN_WINDOW = 2000

_LX_SIBLING_WINDOW = 200

_LX_RETRY_LOCK_KEY = 71240919


def _lx_retry_due(lj, now: datetime) -> Optional[datetime]:
    """这条领星记录**什么时候该自动重试**;不该自动重试 → None。

    只认新代码写的失败(决策 42:上线前的旧失败只能手动重推);用尽(auto_attempts ≥ 5)、
    成功、跳过、正在同步(新鲜的 pending)都不算。卡死的 pending(服务重启 / 推到一半
    进程没了)按「在排队那一刻失败」算下一次的时间。
    """
    if not isinstance(lj, dict) or not lj.get(LINGXING_AUTO_MARK):
        return None
    if lingxing_state(lj, now=now) != "failed":
        return None
    n = int(lj.get("auto_attempts") or 0)
    if n >= LINGXING_AUTO_RETRY_MAX:
        return None
    if lj.get("pending"):
        t = _lx_time(lj.get("queued_at"))
        return t + timedelta(minutes=LINGXING_AUTO_RETRY_GAPS_MIN[n]) if t else now
    return _lx_time(lj.get("next_retry_at"))


def _lx_newer_on_sku(db: Session, unit, lj: Dict[str, Any], now: datetime) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    mine = (_lx_time(lj.get("content_at")) or _lx_time(lj.get("at"))
            or _lx_time(lj.get("queued_at")))
    rows = (
        db.query(WarehouseQcUnit.lingxing_json)
        .filter(
            WarehouseQcUnit.target_sku == unit.target_sku,
            WarehouseQcUnit.id != unit.id,
            WarehouseQcUnit.lingxing_json.isnot(None),
        )
        .order_by(WarehouseQcUnit.id.desc())
        .limit(_LX_SIBLING_WINDOW)
        .all()
    )
    newer = busy = False
    for (other,) in rows:
        if not isinstance(other, dict):
            continue
        if mine is not None:
            c = _lx_time(other.get("content_at"))
            if c is not None and c > mine:
                if other.get("ok") is True:
                    return "synced"
                newer = True
        if lingxing_state(other, now=now) == "pending":
            busy = True
    if newer:
        return "newer"
    return "busy" if busy else None


def _lx_retry_lock(db: Session) -> bool:
    """PG:抢事务级 advisory lock(commit 即放)。抢不到 = 另一处正在认领,这一轮整轮让开。
    SQLite(测试)没有这个函数,直接过。"""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return True
    from sqlalchemy import text

    return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"),
                           {"k": _LX_RETRY_LOCK_KEY}).scalar())


def retry_failed_lingxing_units(db: Session, *, client=None, now: Optional[datetime] = None,
                                limit: int = 20, bed_upload=None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx
    if not lx.is_configured():
        return {"skipped": "not_configured"}
    now = now or datetime.now()
    stat = {"processed": 0, "ok": 0, "failed": 0, "superseded": 0, "deferred": 0}

    
    if not _lx_retry_lock(db):
        db.rollback()
        return {"skipped": "busy"}
    scan = (
        db.query(WarehouseQcUnit.id, WarehouseQcUnit.lingxing_json)
        .filter(
            WarehouseQcUnit.status == "质检完成",
            WarehouseQcUnit.lingxing_json.isnot(None),
        )
        .order_by(WarehouseQcUnit.id.desc())
        .limit(_LX_RETRY_SCAN_WINDOW)
        .all()
    )
    due = []
    for uid, lj in scan:
        t = _lx_retry_due(lj, now)
        if t is not None and t <= now:
            due.append((t, uid))
    due.sort()
    locked = {}
    if due:
        locked = {u.id: u for u in (
            db.query(WarehouseQcUnit)
            .filter(WarehouseQcUnit.id.in_([uid for _t, uid in due]))
            .with_for_update(skip_locked=True)
            .populate_existing()
            .all()
        )}
    queued = now.isoformat(timespec="seconds")
    claimed = []
    for _t, uid in due:
        if len(claimed) >= limit:
            break
        unit = locked.get(uid)
        if unit is None:                     
            continue
        lj = unit.lingxing_json if isinstance(unit.lingxing_json, dict) else {}
        t = _lx_retry_due(lj, now)           
        if unit.status != "质检完成" or t is None or t > now:
            continue
        verdict = _lx_newer_on_sku(db, unit, lj, now)
        if verdict == "busy":
            stat["deferred"] += 1
            continue
        if verdict:
            unit.lingxing_json = {
                **{k: v for k, v in lj.items()
                   if k not in ("pending", "queued_at", "next_retry_at")},
                "ok": False, "skipped": True, "at": queued, LINGXING_AUTO_MARK: 1,
                "msg": ("同 SKU 较新一单已同步领星" if verdict == "synced"
                        else "同 SKU 有较新一单，本单不再自动重试"),
            }
            db.flush()                       
            stat["superseded"] += 1
            continue
        claim = {k: v for k, v in lj.items() if k != "next_retry_at"}
        claim.update({"pending": True, "queued_at": queued, LINGXING_AUTO_MARK: 1,
                      "auto_attempts": int(lj.get("auto_attempts") or 0) + 1})
        unit.lingxing_json = claim
        db.flush()
        claimed.append((uid, claim))
    db.commit()

    
    pace = getattr(lx, "_serialize_write", None)   
    for uid, claim in claimed:
        try:
            unit = db.get(WarehouseQcUnit, uid, populate_existing=True)
            if unit is None or unit.lingxing_json != claim:
                db.rollback()
                continue
            if pace is not None:
                pace()
            _push_and_settle(db, unit, client=lx, bed_upload=bed_upload, force=True)
            db.commit()
            st = lingxing_state(unit.lingxing_json, now=now)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("event=qc.lingxing_retry.unit_failed unit=%s: %s", uid, exc)
            st = "failed"
        stat["processed"] += 1
        if st in ("ok", "failed"):
            stat[st] += 1
    logger.info(
        "event=qc.lingxing_retry.done processed=%s ok=%s failed=%s superseded=%s deferred=%s",
        stat["processed"], stat["ok"], stat["failed"], stat["superseded"], stat["deferred"])
    return stat


def get_item_row(db: Session, qc_item_id: int):
    """按 id 取 ORM 行(不是 dict)—— 需要直接改字段的调用方用它。"""
    return db.get(WarehouseQcItem, qc_item_id)






PRINTABLE_UNIT_STATUS = "质检完成"



PRINT_QUEUE_LIMIT = 500





PRINT_QUEUE_GROUP_BY = ("person", "board")
PRINT_QUEUE_GROUP_BY_DEFAULT = "person"



JUST_CLOSED_BOARD_LIMIT = 6


def boards_awaiting_sheet(
    db: Session, *, since: datetime, limit: int = JUST_CLOSED_BOARD_LIMIT
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from .models import WarehouseQcUnit

    rows = (
        db.query(WarehouseBoard)
        .filter(
            WarehouseBoard.closed_at.isnot(None),
            WarehouseBoard.closed_at >= since,
            WarehouseBoard.sheet_printed_at.is_(None),
            
            
            WarehouseBoard.status == "待组装",
        )
        .order_by(WarehouseBoard.closed_at.desc())
        .limit(max(1, int(limit)))
        .all()
    )
    if not rows:
        return []

    nos = [b.board_no for b in rows]
    counts: Dict[str, int] = {}
    for no, n in (
        db.query(WarehouseQcUnit.board_no, func.count(WarehouseQcUnit.id))
        .filter(WarehouseQcUnit.board_no.in_(nos))
        .group_by(WarehouseQcUnit.board_no)
        .all()
    ):
        counts[no] = int(n or 0)

    now = datetime.now()
    out: List[Dict[str, Any]] = []
    for b in rows:
        
        
        mins = int(max(0, (now - b.closed_at).total_seconds()) // 60)
        out.append({
            "board_no": b.board_no,
            "board_status": b.status,
            "closed_at": b.closed_at.isoformat(),
            "closed_by_name": b.closed_by_name,
            "closed_minutes": mins,
            "unit_count": counts.get(b.board_no, 0),
        })
    return out


def list_print_queue(
    db: Session,
    *,
    q: str = "",
    qc_user: str = "",
    days: int = 7,
    only_unprinted: bool = False,
    group_by: str = PRINT_QUEUE_GROUP_BY_DEFAULT,
) -> Dict[str, Any]:
    """打印台的待打清单 —— 默认按**人**分组,最近做完的排最前。

    现场路径是「手机上质检 → 走到电脑前打印」:到了电脑前,人手上既没有单元号、
    也不一定记得板号。所以这里回的是一张**待办清单**,不是精确取数
    (精确取数是 `list_units_for_label`,打印预览仍然走它)。

    🔴 **不带 `barcode_svg`。** 那是每行一段 Code128 SVG,几十行能把响应撑大
       几十倍,而列表根本不渲染条码 —— 条码只在打印预览里出现。

    `group_by`:

      * `person`(默认)按质检员分组,组按「组内最新 `qc_at`」倒序、组内也按
        `qc_at` 倒序。新流程是**做完一件打一件**,这时候板号多半还不存在。
      * `board` 按板分组,`未上板` 那组固定排第一 —— 面单与小标签「质检完成就能
        打、不等封板」,这批货恰恰最需要打,排在已封板的板后面等于藏起来。

    🔴 每个组带 `kind`(`person` / `board`)。**前端不许靠「`board_no` 是不是
       null」去猜是哪种组** —— 按人分组时它对每一组都是 null,猜出来的结果是
       「点张三的小标签,打出来是李四那堆」,而纸已经贴到货上了。

    `sheet_printable` / `closed_by_name` 这类板属性**只在 board 模式出现**。
    刚封、组装单还没打的板另走 `just_closed`(见 `boards_awaiting_sheet`)。

    `only_unprinted` 的口径是**这个单元还有东西没打**(面单或小标签任一未打),
    不是「两样都没打」—— 只打了面单的单元仍然欠一张小标签。

    `relabel`(#13):质检完成之后改过面单上的尺寸、面单还没重打 —— 行上标「尺寸已修改 · 需重打」;
    这类单元按修改时间进天数窗口(qc_at 早于窗口也列)。
    """
    from .models import WarehouseQcUnit

    since = datetime.now() - timedelta(days=max(1, min(int(days or 7), 365)))
    
    
    
    in_window = WarehouseQcUnit.qc_at >= since
    edited_ids = _relabel_unit_ids(db, since=since)
    if edited_ids:
        in_window = or_(in_window, WarehouseQcUnit.id.in_(sorted(edited_ids)))
    query = db.query(WarehouseQcUnit).filter(
        WarehouseQcUnit.status == PRINTABLE_UNIT_STATUS,
        in_window,
    )

    kw = (q or "").strip()
    if kw:
        like = f"%{kw}%"
        
        
        po_hits = (
            db.query(WarehouseQcItem.unit_id)
            .filter(WarehouseQcItem.order_sn.ilike(like))
            .scalar_subquery()
        )
        query = query.filter(
            or_(
                WarehouseQcUnit.target_sku.ilike(like),
                WarehouseQcUnit.target_product_name.ilike(like),
                WarehouseQcUnit.board_no.ilike(like),
                WarehouseQcUnit.id.in_(po_hits),
            )
        )

    if (qc_user or "").strip():
        query = query.filter(WarehouseQcUnit.qc_user_name == qc_user.strip())

    if only_unprinted:
        query = query.filter(
            or_(
                WarehouseQcUnit.label_printed_at.is_(None),
                WarehouseQcUnit.tag_printed_at.is_(None),
            )
        )

    
    
    
    
    
    
    
    
    query = query.filter(
        ~(or_(WarehouseQcUnit.board_no.is_(None), WarehouseQcUnit.board_no == "")
          & WarehouseQcUnit.board_loaded_at.isnot(None))
    )

    
    rows = (
        query.order_by(WarehouseQcUnit.qc_at.desc(), WarehouseQcUnit.id.desc())
        .limit(PRINT_QUEUE_LIMIT + 1)
        .all()
    )
    truncated = len(rows) > PRINT_QUEUE_LIMIT
    units = rows[:PRINT_QUEUE_LIMIT]

    
    
    sets: Dict[int, Optional[int]] = {}
    sets_exp: Dict[int, Optional[int]] = {}
    if units:
        item_rows = (
            db.query(WarehouseQcItem)
            .filter(WarehouseQcItem.unit_id.in_([u.id for u in units]))
            .all()
        )
        by_unit: Dict[int, List[Any]] = {}
        for r in item_rows:
            by_unit.setdefault(r.unit_id, []).append(r)
        from .resupply_work import effective_children_for_units
        projected = effective_children_for_units(db, units)
        for u in units:
            sets[u.id] = sets_available(by_unit.get(u.id, []), projected[u.id])
            
            
            
            sets_exp[u.id] = sets_expected(
                by_unit.get(u.id, []), u.combo_children_json,
                kind=u.kind, plan_sn=u.plan_sn)

    boards: Dict[str, WarehouseBoard] = {}
    board_nos = sorted({(u.board_no or "").strip() for u in units if u.board_no})
    if board_nos:
        boards = {
            b.board_no: b
            for b in db.query(WarehouseBoard)
            .filter(WarehouseBoard.board_no.in_(board_nos))
            .all()
        }

    
    relabel = _relabel_unit_ids(
        db, unit_ids=[u.id for u in units if u.label_printed_at is None])

    now = datetime.now()
    briefs: List[Dict[str, Any]] = []
    for u in units:
        got = _unit_brief(u)
        got["relabel"] = u.id in relabel
        got["sets_available"] = sets.get(u.id)
        
        got["sets_expected"] = sets_exp.get(u.id)
        
        
        got["qc_at"] = u.qc_at.isoformat() if u.qc_at else None
        
        
        got["qc_minutes"] = (
            int(max(0, (now - u.qc_at).total_seconds()) // 60) if u.qc_at else None
        )
        got["label_printed_at"] = (
            u.label_printed_at.isoformat() if u.label_printed_at else None
        )
        got["label_printed_by_name"] = u.label_printed_by_name
        got["tag_printed_at"] = (
            u.tag_printed_at.isoformat() if u.tag_printed_at else None
        )
        got["tag_printed_by_name"] = u.tag_printed_by_name
        briefs.append(got)

    mode = (group_by or "").strip()
    if mode not in PRINT_QUEUE_GROUP_BY:
        mode = PRINT_QUEUE_GROUP_BY_DEFAULT

    if mode == "board":
        groups = _print_groups_by_board(briefs, boards)
    else:
        groups = _print_groups_by_person(briefs)

    kids, kids_truncated = _print_queue_kids(
        db, since=since, kw=kw, qc_user=qc_user, only_unprinted=only_unprinted)

    
    
    
    qc_users = sorted({u.qc_user_name for u in units if u.qc_user_name}
                      | {k["precheck_by_name"] for k in kids if k["precheck_by_name"]})

    return {
        "group_by": mode,
        "groups": groups,
        
        "just_closed": boards_awaiting_sheet(db, since=since),
        
        "kids": kids,
        "qc_users": qc_users,
        "truncated": truncated or kids_truncated,
    }


def _print_queue_kids(
    db: Session, *, since: datetime, kw: str, qc_user: str, only_unprinted: bool,
) -> Tuple[List[Dict[str, Any]], bool]:
    """打印台「子件标签」那一块:**预检过、这一套还没开始正规质检**的组合品子件(批次 D)。

    现场路径与面单一样:手机上预检 → 走到电脑前打子件标签 → 贴上 → 放进等货池。

    - 判据是 `precheck_at` 有值,不是「在等货池里」—— 子件标签是预检之后才贴的(需求原文
      「先到的子体可以先完成质检工作……可以打印 100*100 的标签」)。
    - `qc_started_at IS NULL` 把「一套凑齐、已经开始正规质检」的剔掉:那时子件拿去组装,
      标签没用了。预检本身不盖 `qc_started_at`(拍板 2「不锁归属」),所以这一条只在正规质检时变。
    - 预检异常的也列:货同样在等货池里等着,状态写在行上,打不打由人定。
    - 搜索 / 质检员 / 天数 / 只看未打四个筛子都吃,质检员按**预检人**对。
    """
    from .models import WarehouseQcUnit

    query = (
        db.query(WarehouseQcItem, WarehouseQcUnit)
        .join(WarehouseQcUnit, WarehouseQcUnit.id == WarehouseQcItem.unit_id)
        .filter(
            WarehouseQcItem.precheck_at.isnot(None),
            WarehouseQcItem.precheck_at >= since,
            WarehouseQcUnit.kind == "combo",
            WarehouseQcUnit.qc_started_at.is_(None),
        )
    )
    if kw:
        like = f"%{kw}%"
        query = query.filter(or_(
            WarehouseQcItem.sku.ilike(like),
            WarehouseQcItem.product_name.ilike(like),
            WarehouseQcItem.order_sn.ilike(like),
            WarehouseQcItem.logistics_no.ilike(like),
            WarehouseQcUnit.target_sku.ilike(like),
        ))
    if (qc_user or "").strip():
        query = query.filter(WarehouseQcItem.precheck_by_name == qc_user.strip())
    if only_unprinted:
        query = query.filter(WarehouseQcItem.kid_label_printed_at.is_(None))

    got = (
        query.order_by(WarehouseQcItem.precheck_at.desc(), WarehouseQcItem.id.desc())
        .limit(PRINT_QUEUE_LIMIT + 1)
        .all()
    )
    out = [{
        "id": row.id,
        "sku": row.sku,
        "product_name": row.product_name,
        "order_sn": row.order_sn,
        "logistics_no": row.logistics_no,
        "target_sku": unit.target_sku,
        "precheck_at": row.precheck_at.isoformat() if row.precheck_at else None,
        "precheck_by_name": row.precheck_by_name,
        "exception_id": row.exception_id,
        "kid_label_printed_at": (
            row.kid_label_printed_at.isoformat() if row.kid_label_printed_at else None
        ),
        "kid_label_printed_by_name": row.kid_label_printed_by_name,
    } for row, unit in got[:PRINT_QUEUE_LIMIT]]
    return out, len(got) > PRINT_QUEUE_LIMIT



KID_LABEL_LIMIT = 50


def _kid_logistics_companies(db: Session, rows) -> Dict[int, Optional[str]]:
    """优先本箱收货快照，历史缺失一次批量补查；查询不写历史记录。"""
    from purchase_warehouse.receiving import erp_source
    from purchase_warehouse.receiving.models import WarehousePackage
    from purchase_warehouse.waybills import package_lookup_numbers

    packages = {}
    package_ids = {r.package_id for r in rows if r.package_id}
    if package_ids:
        try:
            with db.begin_nested():
                packages = {p.id: p for p in db.query(WarehousePackage)
                            .filter(WarehousePackage.id.in_(package_ids)).all()}
        except Exception:
            logger.warning("qc.kid_label.package_unavailable")
    result: Dict[int, Optional[str]] = {}
    missing = {}
    for row in rows:
        no = (row.logistics_no or "").strip()
        pkg = packages.get(row.package_id)
        
        own_package = pkg is not None and no == (pkg.logistics_no or "").strip()
        saved = (pkg.logistics_company or "").strip() if own_package else ""
        result[row.id] = saved or None
        if not saved and no:
            missing[row.id] = package_lookup_numbers(pkg) if own_package else [no]
    numbers = list(dict.fromkeys(no for nos in missing.values() for no in nos))
    if not numbers:
        return result
    try:
        companies = erp_source.fetch_logistics_companies(numbers)
    except Exception:
        logger.warning("qc.kid_label.logistics_company_unavailable")
        return result
    for row_id, nos in missing.items():
        for no in nos:
            if no in companies:
                result[row_id] = companies[no]
                break  
    return result


def kid_label_rows(db: Session, ids: List[int]) -> List[Dict[str, Any]]:
    """子件 100×100 标签要印的东西,每个**子件点数行**一张(`qc/kid_label_pdf.py`)。

    只收**组合品**的子件行;独立品、不存在的 id 直接丢掉 —— 打印是辅助动作,一个脏 id
    不该让整批打不出来(一张都不剩时由调用方报错)。纸序与调用方给的顺序一致,重复的只出一张。

    SKU / 中文名 / 采购单 / 采购数量 / 物流单号在点数行上，所属组合品 /
    加工计划号 / 目的仓在单元上。快递公司优先本箱快照，缺失按准确单号只读补查。
    """
    from .models import WarehouseQcUnit

    want = list(dict.fromkeys(int(i) for i in ids))[:KID_LABEL_LIMIT]
    if not want:
        return []
    rows = {r.id: r for r in
            db.query(WarehouseQcItem).filter(WarehouseQcItem.id.in_(want)).all()}
    unit_ids = {r.unit_id for r in rows.values() if r.unit_id}
    units = ({u.id: u for u in
              db.query(WarehouseQcUnit).filter(WarehouseQcUnit.id.in_(unit_ids)).all()}
             if unit_ids else {})
    printable = [r for r in rows.values() if r.unit_id in units and units[r.unit_id].kind == "combo"]
    companies = _kid_logistics_companies(db, printable)
    out: List[Dict[str, Any]] = []
    for i in want:
        r = rows.get(i)
        u = units.get(r.unit_id) if r is not None else None
        if u is None or u.kind != "combo":
            continue
        out.append({
            "id": r.id,
            "sku": r.sku,
            "product_name": r.product_name,
            "order_sn": r.order_sn,
            "quantity_expected": r.quantity_expected,
            "logistics_no": r.logistics_no,
            "logistics_company": companies.get(r.id),
            "target_sku": u.target_sku,
            "ptp_sn": u.ptp_sn,
            "warehouse_name": u.warehouse_name or r.warehouse_name,
        })
    return out


def _print_groups_by_board(
    briefs: List[Dict[str, Any]], boards: Dict[str, WarehouseBoard]
) -> List[Dict[str, Any]]:
    """按板分组,`未上板` 固定第一组 —— 攒板 / 补打 / 对板时的旧视角。"""
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for got in briefs:
        grouped.setdefault((got.get("board_no") or "").strip(), []).append(got)

    groups: List[Dict[str, Any]] = []
    for key in [""] + sorted(k for k in grouped if k):
        rows_in = grouped.get(key)
        if not rows_in:
            continue
        board = boards.get(key)
        groups.append({
            "kind": "board",
            "board_no": key or None,
            "board_status": board.status if board else None,
            "closed_by_name": board.closed_by_name if board else None,
            "closed_at": (
                board.closed_at.isoformat() if board and board.closed_at else None
            ),
            "sheet_printed_at": (
                board.sheet_printed_at.isoformat()
                if board and board.sheet_printed_at else None
            ),
            "sheet_printed_by_name": board.sheet_printed_by_name if board else None,
            
            
            "sheet_printable": bool(board and board.closed_at),
            "units": rows_in,
        })
    return groups


def _print_groups_by_person(briefs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按质检员分组,最近做完的人排最前 —— 「做完一件打一件」的默认视角。

    🔴 排序键一律 `or ""` 兜底:`qc_at` 可空(`models.py` 上就是 nullable),
       `None` 与 `str` 一比就是 TypeError → 整个打印台 500,不是少排一行。
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for got in briefs:
        grouped.setdefault(got.get("qc_user_name") or "", []).append(got)

    groups: List[Dict[str, Any]] = []
    for name, rows_in in grouped.items():
        rows_in.sort(key=lambda r: r.get("qc_at") or "", reverse=True)
        groups.append({
            "kind": "person",
            
            "qc_user_name": name or None,
            "unit_count": len(rows_in),
            "latest_qc_at": rows_in[0].get("qc_at"),
            "latest_minutes": rows_in[0].get("qc_minutes"),
            "units": rows_in,
        })
    groups.sort(key=lambda g: g.get("latest_qc_at") or "", reverse=True)
    return groups


def mark_printed(
    db: Session,
    *,
    kind: str,
    user,
    unit_ids: Optional[List[int]] = None,
    board_no: str = "",
    undo: bool = False,
    item_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """记 / 撤「打印过了」。

    🔴 **由前端在点「确认打印」那一刻调,不要挂在 `afterprint` 上** ——
       浏览器在用户**取消**打印时同样触发 afterprint,挂上去会记出假的「已打」。

    痕迹只留最后一次(重印是常态:纸会弄脏、会丢),`undo` 把它置空。
    `kid`(子件标签)按**点数行**记,用 `item_ids`;面单 / 小标签按单元,组装单按板。
    """
    from .models import WarehouseQcUnit

    _, who = _who(user)
    stamp = None if undo else datetime.now()
    name = None if undo else who

    if kind == "kid":
        kid_ids = [int(i) for i in (item_ids or [])]
        if not kid_ids:
            raise ValueError("没有要标记的子件")
        kid_rows = (
            db.query(WarehouseQcItem)
            .filter(WarehouseQcItem.id.in_(kid_ids[:PRINT_QUEUE_LIMIT]))
            .all()
        )
        for row in kid_rows:
            row.kid_label_printed_at = stamp
            row.kid_label_printed_by_name = name
        return {"kind": kind, "marked": len(kid_rows), "printed_at": (
            stamp.isoformat() if stamp else None)}

    if kind == "sheet":
        no = (board_no or "").strip()
        if not no:
            raise ValueError("打组装单要板号")
        board = (
            db.query(WarehouseBoard)
            .filter(WarehouseBoard.board_no == no)
            .one_or_none()
        )
        if board is None:
            raise ValueError("周转板不存在")
        board.sheet_printed_at = stamp
        board.sheet_printed_by_name = name
        return {"kind": kind, "board_no": no, "printed_at": (
            stamp.isoformat() if stamp else None)}

    if kind not in ("label", "tag"):
        raise ValueError(f"未知的打印类型「{kind}」")

    ids = [int(i) for i in (unit_ids or [])]
    if not ids:
        raise ValueError("没有要标记的质检单元")
    rows = (
        db.query(WarehouseQcUnit)
        .filter(WarehouseQcUnit.id.in_(ids[:PRINT_QUEUE_LIMIT]))
        .all()
    )
    for row in rows:
        if kind == "label":
            row.label_printed_at = stamp
            row.label_printed_by_name = name
        else:
            row.tag_printed_at = stamp
            row.tag_printed_by_name = name
    return {"kind": kind, "marked": len(rows), "printed_at": (
        stamp.isoformat() if stamp else None)}


def list_units_for_label(
    db: Session, *, ids: str = "", board_no: str = ""
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc.barcode import code128_svg

    from .models import WarehouseQcUnit

    q = db.query(WarehouseQcUnit)
    parsed: List[int] = []
    for part in (ids or "").split(","):
        part = part.strip()
        if part.isdigit():
            parsed.append(int(part))
    if parsed:
        q = q.filter(WarehouseQcUnit.id.in_(parsed[:200]))
    elif (board_no or "").strip():
        q = q.filter(WarehouseQcUnit.board_no == board_no.strip())
    else:
        return []

    out: List[Dict[str, Any]] = []
    for unit in q.filter(WarehouseQcUnit.status != "已终止").order_by(WarehouseQcUnit.id).limit(200).all():
        brief = unit_detail(db, unit)
        
        
        
        brief["barcode_svg"] = code128_svg(str(unit.id), show_text=False)
        out.append(brief)
    return out


def _unit_package(db: Session, rows, *, include_order_progress=False) -> Optional[Dict[str, Any]]:
    """这个单元的货是从哪一箱来的 —— 优先取实际作业行所属的包裹。

    与 `_child_location` 同口径:组合品跨包裹时取哪一箱都不完全对,
    但录入屏顶部那行小字只是**背景信息**(货从哪来),不是判定依据,
    无实际作业行时再取第一行；旧范围里的空白候选箱不能冒充当前已检箱。
    每个子件的箱号仍由子件清单逐行展示。
    """
    pid = next((r.package_id for r in rows if r.package_id and arrival_scope.worked(r)), None)
    if pid is None:
        pid = next((r.package_id for r in rows if r.package_id), None)
    if not pid:
        return None

    
    
    
    
    
    
    try:
        with db.begin_nested():
            from purchase_warehouse.receiving.models import WarehousePackage

            pkg = db.get(WarehousePackage, pid)
    except Exception as exc:
        print(f"[qc] 取包裹上下文跳过(收货表不可用): {type(exc).__name__}: {exc}")
        return None
    if pkg is None:
        return None
    
    
    
    from .home import _hours_since
    from .trace import _manual_flags
    from purchase_warehouse.receiving.progress import package_order_progress

    
    flag = (_manual_flags(db, [pkg.id]).get(pkg.id)
            if pkg.status in ("已签收", "质检中") else None)
    return {
        "package_id": pkg.id,
        "logistics_no": pkg.logistics_no,
        "no_source": pkg.no_source,
        "staging_location": pkg.staging_location,
        "status": pkg.status,
        "company": pkg.company,
        "waited_hours": _hours_since(pkg.received_at),
        "urgent_flagged": bool(flag),
        "urgent_flag_id": flag.id if flag else None,
        "urgent_flagged_by_name": flag.marked_by_name if flag else None,
        
        "order_sns": list(dict.fromkeys(
            [r.order_sn for r in rows if r.order_sn and r.package_id == pid])),
        
        "order_progress": (package_order_progress(db, [pkg]).get(pkg.id, [])
                           if include_order_progress else []),
        "pending_items": (db.query(WarehouseQcItem).filter(
            WarehouseQcItem.package_id == pkg.id,
            ~WarehouseQcItem.status.in_(("质检完成", "已终止"))).count()
            if include_order_progress else None),
    }


def unit_detail(db: Session, unit, *, include_order_progress=False,
                include_assembly_exceptions=False) -> Dict[str, Any]:
    """单元的完整信息 —— **入库(049)扫面单条码后拿的就是这一份**(设计 §5.4)。

    八项里六项在单元上:交付 SKU / 数量 / 尺寸毛重 / 包材打包 / 等级 / 板号,
    另两项(采购单号、质检员)分别来自点数行与单元自己。
    内部批量调用默认不读取整单登记箱数；工作台单项详情显式开启。
    """
    def _f(v):
        return None if v is None else float(v)

    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id == unit.id)
        .order_by(WarehouseQcItem.item_id)
        .all()
    )
    got = _unit_brief(unit)
    from .quantity_batches import handoff_for_units
    got["batch_handoff"] = handoff_for_units(db, [unit]).get(unit.id)
    from .quantity_operations import procurement_review
    got["procurement_review"] = procurement_review(db, unit.id)
    if include_order_progress:
        from . import quantity_batches
        got["quantity_batch"] = quantity_batches.context(db, unit, rows)
        got["goods_progress"] = quantity_batches.goods_progress(
            db, {r.order_sn for r in rows if r.order_sn})
    from .assembly_exceptions import reports_for_units
    got["assembly_exception_reports"] = (reports_for_units(db, [unit.id]).get(unit.id, [])
                                  if include_assembly_exceptions else [])
    from . import termination
    from purchase_warehouse.receiving.models import WarehousePackage

    package_ids = {r.package_id for r in rows if r.package_id}
    packages = {}
    try:
        with db.begin_nested():
            packages = {p.id: p for p in db.query(WarehousePackage)
                        .filter(WarehousePackage.id.in_(package_ids)).all()} if package_ids else {}
    except Exception:
        logger.warning("qc.arrival.locations_unavailable unit=%s", unit.id)
    got["arrival_scope"] = [{
        "qc_item_id": r.id, "package_id": r.package_id, "sku": r.sku,
        "order_sn": r.order_sn, "logistics_no": r.logistics_no,
        "arrival_status": packages[r.package_id].arrival_status
        if r.package_id in packages else None,
        "quantity": r.quantity_actual,
        "staging_location": packages[r.package_id].staging_location
        if r.package_id in packages else None,
    } for r in rows]
    from .resupply_work import unit_links
    if include_order_progress:
        got["resupply_links"] = unit_links(db, unit.id)
    got["review_recipient_names"] = review_recipient_names(db, unit)

    got["termination"] = termination.detail(db, unit.id) if unit.status == "已终止" else None
    
    try:
        with db.begin_nested():
            got["exceptions"] = termination.exceptions(db, rows)
    except Exception:
        got["exceptions"] = None
    from .resupply_work import effective_children
    source_children = effective_children(db, unit)
    got["material_sources"] = [{"sku": c.get("sku"), **c["qualified_source"]}
                               for c in source_children if c.get("qualified_source")]
    got.update({
        **arrival_scope.info(db, unit, rows),
        "target_product_name": unit.target_product_name,
        "package_material": unit.package_material,
        "package_material_qty": unit.package_material_qty,
        "package_method": unit.package_method,
        "package_spec": unit.package_spec,
        "assembly_note": unit.assembly_note,
        "length_cm": _f(unit.length_cm),
        "width_cm": _f(unit.width_cm),
        "height_cm": _f(unit.height_cm),
        "weight_g": _f(unit.weight_g),
        "grade": unit.grade,
        
        "wid": unit.wid,
        "warehouse_name": unit.warehouse_name,
        "warehouse_mixed": unit.warehouse_mixed,
        
        
        "sample_photos": list(unit.sample_photos_json or []),
        "sample_photo_urls": photo_urls(unit.sample_photos_json),
        "missing_photo_kinds": missing_photo_kinds(unit.sample_photos_json),
        "qc_user_name": unit.qc_user_name,
        "qc_at": unit.qc_at.isoformat() if unit.qc_at else None,
        "lingxing": unit.lingxing_json,
        "lingxing_state": lingxing_state(unit.lingxing_json),
        
        "order_sns": sorted({r.order_sn for r in rows if r.order_sn}),
        
        
        "supplier_by_order": {
            r.order_sn: r.supplier_id
            for r in rows if r.order_sn and r.supplier_id is not None
        },
        
        
        
        
        
        "items": [_item_brief(r, unit_status=unit.status, unit_board_no=unit.board_no,
                              unit_kind=unit.kind, unit_target_sku=unit.target_sku)
                  for r in rows],
        
        
        
        
        
        
        
        "package": _unit_package(db, rows, include_order_progress=include_order_progress),
        
        
        
        "sets_available": sets_available(rows, source_children),
        
        
        
        
        "sets_expected": sets_expected(rows, unit.combo_children_json,
                                       kind=unit.kind, plan_sn=unit.plan_sn),
        
        
        
        
        "difficulty": (get_pack_grade(db, unit.target_sku) or {}).get("grade"),
    })
    return got
