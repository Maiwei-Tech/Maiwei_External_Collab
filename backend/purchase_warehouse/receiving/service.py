"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import Text, cast
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session



from purchase_warehouse import source
from purchase_warehouse.waybills import (
    lock_waybill_family,
    normalize_waybill,
    package_lookup_numbers,
    parse_waybill,
    validated_parent,
)
from . import erp_source

from .matcher import pick_waybill_candidates
from .models import WarehousePackage, WarehouseStagingLocation
from .progress import goods_progress_text, package_goods_progress, package_order_progress

Lookup = Callable[[str], List[Dict[str, Any]]]
PoLookup = Callable[[str], List[Dict[str, Any]]]


_PO_RE = re.compile(r"^PO\d+$", re.I)



SOURCE_COMPANY = "迈为"


def find_package_by_number(db, number):
    """原标签及后核实运单都找同一箱；缺159表时只兼容读取原号码。"""
    package = db.query(WarehousePackage).filter_by(logistics_no=number).one_or_none()
    if package is not None:
        return package
    from .procurement_models import WarehousePackageWaybillAlias
    try:
        with db.begin_nested():
            alias = db.query(WarehousePackageWaybillAlias).filter_by(number=number).one_or_none()
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return None
        raise
    return db.get(WarehousePackage, alias.package_id) if alias else None


def verified_waybill_numbers(db, package_id):
    from .procurement_models import WarehousePackageWaybillAlias
    try:
        with db.begin_nested():
            return [row.number for row in db.query(WarehousePackageWaybillAlias)
                    .filter_by(package_id=package_id).order_by(WarehousePackageWaybillAlias.id)]
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42P01" or "no such table" in str(exc.orig):
            return []
        raise


def _summarize_orders(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """采购行 → 按采购单聚合的只读摘要(现场核对用,不给编辑)。"""
    company = erp_source.unique_logistics_company(rows)
    grouped: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sn = row.get("order_sn") or ""
        entry = grouped.setdefault(
            sn, {"order_sn": sn, "supplier_name": row.get("supplier_name"), "sku_count": 0}
        )
        entry["sku_count"] += 1
        if company:
            entry["logistics_company"] = company
    return list(grouped.values())


def resolve_logistics_no(
    lookup: Lookup, candidates: List[str]
) -> Tuple[Optional[str], str, List[Dict[str, Any]]]:
    """逐个候选做反向验证,返回 (选中单号, match_status, 采购单摘要)。

    首选查不到、次选查得到时自动改用次选 —— 这是把「条码选错」与「非本公司货」
    区分开的关键。任一候选查询抛异常即判 pending(源库不可达),绝不降级成 unmatched。
    """
    if not candidates:
        return None, "unmatched", []

    unreachable = False
    for no in candidates:
        if not source.is_scannable_logistics(no):
            continue          
        try:
            rows = lookup(no)
        except Exception:
            unreachable = True
            continue
        if rows:
            return no, "matched", _summarize_orders(rows)

    
    first = candidates[0]
    return first, ("pending" if unreachable else "unmatched"), []


def _resolve_package_match(lookup: Lookup, numbers: List[str]):
    """箱号优先，明确查空才尝试已确认母号；源库异常不伪装成查空。"""
    for no in numbers:
        try:
            rows = lookup(no)
        except Exception:
            return "pending", []
        if rows:
            return "matched", _summarize_orders(rows)
    return "unmatched", []


def resolve_po_to_logistics(po: str, po_lookup: PoLookup) -> str:
    """See the collaboration README for environment and data scope."""
    rows = po_lookup(po)
    if not rows:
        raise ValueError(f"采购单 {po} 查不到,请核对单号")
    nos: List[str] = []
    for row in rows:
        no = (row.get("logistics_order_no") or "").strip()
        if not source.is_scannable_logistics(no):
            continue
        try:
            no = normalize_waybill(no)
        except ValueError:
            continue
        if no not in nos:
            nos.append(no)
    if not nos:
        raise ValueError(f"采购单 {po} 还没填物流单号,无法按快递单收货;请等物流回填或直接输快递单号")
    if len(nos) > 1:
        raise ValueError(f"采购单 {po} 对应 {len(nos)} 个快递单,请直接输快递单号")
    return nos[0]


def _resolve_candidates(
    req, po_lookup: Optional[PoLookup] = None
) -> Tuple[List[str], str, Optional[str], Optional[str]]:
    """把入参统一成 (候选单号列表, 单号来源, 由哪个 PO 反查来的, 给现场的提示)。

    只有 PO 这一条要碰源库 —— 不查采购库就拿不到快递单号,躲不掉。
    条码与手输快递单号都是纯本地计算。

    ⚠️ **手动录入是登记,不是查询。** PO 反查不出快递单号(查无此单 / 还没回填物流号 /
    对应多个)一律**不拦**,回落到用录入的值本身当单号继续走,只把原因作为提示带回去。
    收货员站在货堆前录一个号,系统没有资格因为「我查不到」就拒绝他把这箱货登记进来 ——
    拦下来货还是在那儿,只是账上没有了。
    """
    manual = (req.manual_no or "").strip()
    if manual:
        if manual in source.LOGISTICS_SENTINELS:
            return [], "manual", None, None
        manual = normalize_waybill(manual)
        if _PO_RE.match(manual):
            po_lookup = po_lookup or erp_source.fetch_logistics_by_order_sn
            try:
                return [resolve_po_to_logistics(manual, po_lookup)], "po", manual, None
            except ValueError as exc:
                return [manual], "manual", None, str(exc) + ";已按录入的号登记"
        return [manual], "manual", None, None
    candidates = pick_waybill_candidates([c.model_dump() for c in req.candidates])
    if len(candidates) > 1:
        raise ValueError("识别到多个不同单号，请对准当前这箱的运单条码重扫，或手动核对输入")
    return candidates, "barcode_client", None, None


def _request_parent(req, logistics_no: str) -> Optional[str]:
    parent = validated_parent(req)
    if parent == logistics_no:
        raise ValueError("母单号不能与本箱单号相同，请核对面单")
    return parent


def _check_existing_parent(existing, parent: Optional[str]) -> None:
    if parent and getattr(existing, "parent_logistics_no", None) != parent:
        raise ValueError("这箱已经登记，母单关系与原记录不一致，请联系主管核对，勿重复登记")


def _identity_context(db: Session, logistics_no: str, parent: Optional[str]):
    original = find_package_by_number(db, logistics_no)
    if original is not None:
        logistics_no = original.logistics_no
    family = (db.query(WarehousePackage)
              .filter(WarehousePackage.parent_logistics_no == logistics_no)
              .order_by(WarehousePackage.id).all())
    family = [p for p in family if logistics_no in package_lookup_numbers(p)[1:]]
    if family:
        return {
            "identity_status": "family",
            "identity_note": "这是同票货物的母单，请扫描当前这箱的子单号，勿按母单重复登记",
            "family_packages": [_family_row(p) for p in family],
        }
    if parent:
        legacy = find_package_by_number(db, parent)
        if legacy is not None:
            return {
                "identity_status": "needs_confirmation",
                "identity_note": "这票已有母单收货记录，尚未核对具体箱，请联系主管核对，勿重复登记",
                "family_packages": [_family_row(legacy)],
            }
    return {"identity_status": "new", "identity_note": None, "family_packages": []}


def _family_row(pkg):
    return {"package_id": pkg.id, "logistics_no": pkg.logistics_no,
            "staging_location": pkg.staging_location, "status": pkg.status,
            "received_at": pkg.received_at.isoformat() if pkg.received_at else None}


def _known_child(req) -> bool:
    raw_values = [getattr(req, "manual_no", None)]
    raw_values.extend(c.raw for c in (getattr(req, "candidates", None) or []))
    for raw in raw_values:
        if not raw:
            continue
        try:
            if parse_waybill(raw)["kind"] == "child":
                return True
        except ValueError:
            continue
    return False


def find_resupply_resolution(db: Session, logistics_no: Optional[str]):
    """这个单号是不是某条异常明细登记的补发单号?命中即为补发件。

    `resupply_tracking_no` 有唯一索引,就是为这条路留的 —— 一个补发单号只能挂一条
    明细,否则一件补发货能关掉两条异常。

    ⚠️ **失败即降级,绝不阻断收货。** 补发识别是增强,不是收货的必要条件;异常台的表
    没建好、查询出错、模块导入失败,都只该让这个包裹按普通件收下,而不是让收货员
    卡在现场收不了货。这与本模块「pending 而非 unmatched」是同一条原则:先收下。
    """
    if not logistics_no:
        return None
    try:
        from purchase_warehouse.exception_center.models import (
            WarehouseExceptionResolution,
        )

        
        
        
        
        with db.begin_nested():
            return (
                db.query(WarehouseExceptionResolution)
                .filter(WarehouseExceptionResolution.resupply_tracking_no == logistics_no)
                .filter((WarehouseExceptionResolution.resupply_logistics_revision.is_(None))
                        | (WarehouseExceptionResolution.resupply_logistics_revision <= 0))
                .one_or_none()
            )
    except Exception as exc:
        print(f"[pw-receiving] 补发件识别跳过(不影响收货): {exc}")
        return None


def resupply_info(db: Session, logistics_no: Optional[str]) -> Optional[Dict[str, Any]]:
    """补发件的上下文,给现场看:哪条异常、什么货、补多少。

    只给 resolution_id 没用 —— 收货员要能一眼看懂手上这箱是哪单的补发。
    """
    res = find_resupply_resolution(db, logistics_no)
    if res is None:
        return None
    try:
        from purchase_warehouse.exception_center.models import WarehouseException

        with db.begin_nested():          
            exc = db.get(WarehouseException, res.exception_id)
    except Exception as err:
        print(f"[pw-receiving] 补发件上下文取不到(不影响收货): {err}")
        exc = None
    return {
        "resolution_id": res.id,
        "exception_id": res.exception_id,
        
        
        
        
        "order_sn": exc.order_sn if exc else None,
        "sku": exc.sku if exc else None,
        "product_name": exc.product_name if exc else None,
        "quantity": res.quantity,
        "exception_type": exc.exception_type if exc else None,
    }


def apply_resupply_match(
    match_status: str, orders: List[Dict[str, Any]], resupply: Optional[Dict[str, Any]]
) -> Tuple[str, List[Dict[str, Any]]]:
    """补发件即使采购库里查不到,也算 **matched**。

    `unmatched` 的语义是「确认查过、确实没有,**多半是别家的货**」—— 确认页照这个
    文案提示,还要求收货员指认归属公司。而补发件是我们自己的货,且确切知道是哪张
    PO 的(异常单上就记着)。判成 unmatched 会:现场看到误导文案、被问多余的归属
    公司、在列表里混进真正的外部货、被任何「未匹配待处理」队列错误卷入。

    「匹配」描述的是「这包裹能不能对上我们的采购数据」—— 补发件能对上,只是**匹配
    来源不同**(走异常单而非采购单的物流单号)。来源的区分由 `is_resupply` +
    `resolution_id` 表达,所以不需要新增第四态。

    若采购库里真查到了(供应商事后把补发单号填进了采购单),真实匹配结果优先。
    """
    if resupply is None or match_status == "matched":
        return match_status, orders
    order_sn = resupply.get("order_sn")
    if not order_sn:
        
        return "matched", orders
    return "matched", [{
        "order_sn": order_sn,
        "supplier_name": None,      
        "sku_count": 1,
        "from_resupply": True,      
    }]


def precheck_package(db: Session, req, po_lookup: Optional[PoLookup] = None) -> Dict[str, Any]:
    """第一步的判重 —— **只查本地登记表**,不碰采购库。

    为什么单独一个端点:判重只需要 warehouse_packages.logistics_no 这个唯一索引,
    毫秒级;而采购单匹配要跨库查 MySQL 的 erp_purchase_order_*(连接超时就 5 秒)。把两件事
    捆在一起做,等于让现场为了一次判重去等一次跨库查询 —— 快门白白卡住。
    匹配信息留到第二张照片拍完再要(设计 §4.1 的异步匹配)。

    候选**全部**拿去查,不只查首选:反向验证最终可能选中次选,任何一个收过都算重复。
    """
    candidates, no_source, resolved_from_po, note = _resolve_candidates(req, po_lookup)
    candidates = [c for c in candidates if source.is_scannable_logistics(c)]
    if not candidates:
        raise ValueError("未识别到有效的物流单号,请重拍或手动录入")
    parent = _request_parent(req, candidates[0])

    hits = [p for candidate in candidates if (p := find_package_by_number(db, candidate)) is not None]
    hit = min(hits, key=lambda p: p.id) if hits else None

    logistics_no = hit.logistics_no if hit is not None else candidates[0]
    if hit is not None:
        _check_existing_parent(hit, parent)
        parent = getattr(hit, "parent_logistics_no", None) or parent
    identity = _identity_context(db, logistics_no, None if hit is not None else parent)
    duplicate = hit is not None and identity["identity_status"] != "family"
    if duplicate:
        identity["identity_status"] = "exact"
    out: Dict[str, Any] = {
        "logistics_no": logistics_no,
        "parent_logistics_no": parent,
        "needs_parent_number": _known_child(req) and not parent and not duplicate,
        "no_source": no_source,
        "resolved_from_po": resolved_from_po,
        "note": note,
        "duplicate": duplicate,
        "duplicate_info": None,
        "registration_cancelled": bool(hit and hit.registration_cancelled_at),
        "verified_logistics_numbers": verified_waybill_numbers(db, hit.id) if hit is not None else [],
        **identity,
    }
    if duplicate:
        out["duplicate_info"] = {
            "package_id": hit.id,
            "received_at": hit.received_at.isoformat() if hit.received_at else None,
            "staging_location": hit.staging_location,
        }
    return out


def lookup_package(
    db: Session,
    req,
    lookup: Optional[Lookup] = None,
    po_lookup: Optional[PoLookup] = None,
) -> Dict[str, Any]:
    """确认页用的**只读**查询:定单号 + 查采购单 + 判重,不写任何库。

    这一步会跨库查采购库,是慢的那一半 —— 前端在拍第二张照片时异步发起,
    等走到确认页结果已经回来(设计 §4.1)。判重的快路径见 `precheck_package`。
    """
    lookup = lookup or erp_source.fetch_items_by_logistics
    candidates, no_source, resolved_from_po, note = _resolve_candidates(req, po_lookup)
    if not candidates:
        raise ValueError("未识别到有效的物流单号,请重拍或手动输入")
    logistics_no = candidates[0]
    parent = _request_parent(req, logistics_no)
    existing = find_package_by_number(db, logistics_no)
    if existing is not None:
        _check_existing_parent(existing, parent)
        numbers = package_lookup_numbers(existing)
        parent = next(iter(numbers[1:]), None)
    else:
        numbers = [logistics_no, parent] if parent else [logistics_no]
    from .procurement_links import has_explicit_scope
    if existing is not None and has_explicit_scope(existing):
        match_status, orders = existing.match_status, existing.matched_orders_json
    elif existing is not None and existing.no_source == "internal":
        match_status, orders = "unmatched", []
    else:
        match_status, orders = _resolve_package_match(lookup, numbers)

    
    
    resupply = resupply_info(db, logistics_no)
    if existing is None or not has_explicit_scope(existing):
        match_status, orders = apply_resupply_match(match_status, orders, resupply)

    out: Dict[str, Any] = {
        "logistics_no": logistics_no,
        "parent_logistics_no": parent,
        "needs_parent_number": _known_child(req) and not parent and match_status != "matched",
        "no_source": no_source,
        "match_status": match_status,
        "matched_orders": orders,
        "is_resupply": resupply is not None or bool(existing and existing.is_resupply),
        "resolution_id": (resupply["resolution_id"] if resupply else
                          existing.resolution_id if existing is not None else None),
        "resupply": resupply,
        "duplicate": False,
        "duplicate_info": None,
        "registration_cancelled": bool(existing and existing.registration_cancelled_at),
        "verified_logistics_numbers": verified_waybill_numbers(db, existing.id) if existing is not None else [],
        "resolved_from_po": resolved_from_po,
        "note": note,
    }

    if existing is not None:
        out["duplicate"] = True
        out["duplicate_info"] = {
            "package_id": existing.id,
            "received_at": existing.received_at.isoformat() if existing.received_at else None,
            "staging_location": existing.staging_location,
        }
    identity = _identity_context(db, logistics_no, None if existing is not None else parent)
    if existing is not None and identity["identity_status"] != "family":
        identity["identity_status"] = "exact"
        out["needs_parent_number"] = False
    if identity["identity_status"] == "family":
        out["duplicate"] = False
        out["duplicate_info"] = None
    out.update(identity)
    
    progress_package = WarehousePackage(id=existing.id if existing is not None else None,
                                         matched_orders_json=orders)
    out["order_progress"] = package_order_progress(db, [progress_package])[progress_package.id]
    out["goods_progress"] = package_goods_progress(db, [progress_package])[progress_package.id]
    return out


def register_package(db: Session, req, user, lookup: Optional[Lookup] = None) -> Dict[str, Any]:
    """确认页提交 → 落库。单号已由 lookup 定好,这里不再重新挑码。

    防重仍在此再查一次(lookup 与提交之间可能有别人先收了),硬闸是 logistics_no 唯一索引。
    """
    lookup = lookup or erp_source.fetch_items_by_logistics

    if not (req.logistics_no or "").strip():
        raise ValueError("缺少物流单号")
    logistics_no = normalize_waybill(req.logistics_no)
    if (req.no_source == "internal" or logistics_no.startswith("MWRC")):
        raise ValueError("内部箱请使用无运单登记入口，勿按运单另行登记")
    parent = _request_parent(req, logistics_no)
    if not (req.staging_location or "").strip():
        raise ValueError("请选择暂存位")
    lock_waybill_family(db, logistics_no, parent)

    existing = find_package_by_number(db, logistics_no)
    if existing is not None:
        _check_existing_parent(existing, parent)
        identity = _identity_context(db, existing.logistics_no, None)
        if identity["identity_status"] == "family":
            raise ValueError(identity["identity_note"])
        return _registration_result(existing, duplicate=True, db=db)

    identity = _identity_context(db, logistics_no, parent)
    if identity["identity_status"] != "new":
        raise ValueError(identity["identity_note"])
    if parent and not (req.label_photo_url or "").strip():
        raise ValueError("确认母子单关系时请保留面单照片")

    
    
    
    
    
    
    match_status, orders = _resolve_package_match(
        lookup, [logistics_no, parent] if parent else [logistics_no])

    
    
    resupply = resupply_info(db, logistics_no)
    match_status, orders = apply_resupply_match(match_status, orders, resupply)

    pkg = WarehousePackage(
        logistics_no=logistics_no,
        logistics_company=erp_source.unique_logistics_company(orders),
        parent_logistics_no=parent,
        parent_relation_json=_parent_evidence(req, user, req.label_photo_url) if parent else None,
        label_photo_url=req.label_photo_url,
        package_photo_url=req.package_photo_url,
        no_source=req.no_source or "barcode_client",
        match_status=match_status,
        matched_orders_json=orders,
        staging_location=req.staging_location.strip(),
        arrival_status=req.arrival_status or "normal",
        
        
        
        company=(req.company or "").strip()
        or (SOURCE_COMPANY if match_status == "matched" else None),
        remark=(req.remark or "").strip() or None,
        is_resupply=resupply is not None,
        resolution_id=resupply["resolution_id"] if resupply is not None else None,
        status="已签收",
        received_by=getattr(user, "id", None),
        received_by_name=(getattr(user, "full_name", None) or getattr(user, "username", None)),
        received_at=datetime.now(),
    )
    try:
        with db.begin_nested():
            db.add(pkg)
            db.flush()
    except IntegrityError:
        
        existing = find_package_by_number(db, logistics_no)
        if existing is None:
            raise
        _check_existing_parent(existing, parent)
        return _registration_result(existing, duplicate=True, db=db)

    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "received", pkg)
    return _registration_result(pkg, db=db)


def _parent_evidence(req, user, label_photo_url):
    return {
        "confirmed": True,
        "method": "label_confirmed",
        "actor_id": getattr(user, "id", None),
        "actor_name": getattr(user, "full_name", None) or getattr(user, "username", None),
        "confirmed_at": datetime.now().isoformat(),
        "note": (getattr(req, "parent_confirmation_note", None) or "").strip() or None,
        "label_photo_url": label_photo_url,
    }


def confirm_parent_relation(
    db: Session, package_id: int, req, user, *, can_manage: bool = False,
    lookup: Optional[Lookup] = None,
) -> Dict[str, Any]:
    """已收、未进入质检的箱显式补关系；不改箱身份、原收货时间和照片。"""
    pkg = db.get(WarehousePackage, package_id)
    if pkg is None:
        raise ValueError("包裹不存在")
    uid = getattr(user, "id", None)
    if not can_manage and (uid is None or pkg.received_by != uid):
        raise PermissionError("只有原登记人或云仓主管可以补充母单关系")
    number = normalize_waybill(pkg.logistics_no)
    if number != pkg.logistics_no:
        raise ValueError("原记录的单号需要更正，请联系主管核对，不能用补母单代替单号纠错")
    parent = _request_parent(req, number)
    if not parent:
        raise ValueError("请填写面单上的母单号")
    lock_waybill_family(db, pkg.logistics_no, parent)
    pkg = (db.query(WarehousePackage).filter(WarehousePackage.id == package_id)
           .populate_existing().with_for_update().one())
    if pkg.status != "已签收":
        raise ValueError("这箱已经进入后续流程，请联系主管核对原记录")
    from purchase_warehouse.qc.models import WarehouseQcItem

    with db.begin_nested():
        has_qc = db.query(WarehouseQcItem.id).filter(
            WarehouseQcItem.package_id == package_id).first() is not None
    if has_qc:
        raise ValueError("这箱已有质检明细，请联系主管核对，不能直接补改母单关系")
    old_parent = getattr(pkg, "parent_logistics_no", None)
    if old_parent and old_parent != parent:
        raise ValueError("母单关系与原记录不一致，请联系主管核对")
    if parent in package_lookup_numbers(pkg)[1:]:
        return _registration_result(pkg, db=db)
    identity = _identity_context(db, pkg.logistics_no, parent)
    if identity["identity_status"] != "new":
        raise ValueError(identity["identity_note"])
    photo = pkg.label_photo_url or (getattr(req, "label_photo_url", None) or "").strip()
    if not photo:
        raise ValueError("确认母子单关系时请保留面单照片")
    from .procurement_links import has_explicit_scope
    if has_explicit_scope(pkg):
        match_status, orders = pkg.match_status, pkg.matched_orders_json
    else:
        match_status, orders = _resolve_package_match(
            lookup or erp_source.fetch_items_by_logistics, [pkg.logistics_no, parent])
    
    resupply = resupply_info(db, pkg.logistics_no)
    if not has_explicit_scope(pkg):
        match_status, orders = apply_resupply_match(match_status, orders, resupply)
    if (not has_explicit_scope(pkg) and match_status != "matched"
            and pkg.is_resupply and pkg.matched_orders_json):
        match_status, orders = "matched", pkg.matched_orders_json
    pkg.parent_logistics_no = parent
    pkg.parent_relation_json = _parent_evidence(req, user, photo)
    pkg.match_status = match_status
    pkg.matched_orders_json = orders
    if not pkg.logistics_company:
        pkg.logistics_company = erp_source.unique_logistics_company(orders)
    if match_status == "matched" and not pkg.company:
        pkg.company = SOURCE_COMPANY
    db.flush()
    return _registration_result(pkg, db=db)


def _registration_result(pkg, *, duplicate: bool = False, db=None):
    return {
        "package_id": pkg.id,
        "logistics_no": pkg.logistics_no,
        "parent_logistics_no": getattr(pkg, "parent_logistics_no", None),
        "no_source": pkg.no_source,
        "match_status": pkg.match_status,
        "staging_location": pkg.staging_location,
        "arrival_status": pkg.arrival_status,
        "company": pkg.company,
        "remark": pkg.remark,
        "matched_orders": pkg.matched_orders_json or [],
        "order_progress": (package_order_progress(db, [pkg])[pkg.id] if db is not None else []),
        "goods_progress": (package_goods_progress(db, [pkg])[pkg.id] if db is not None else []),
        "is_resupply": pkg.is_resupply,
        "resolution_id": pkg.resolution_id,
        "registration_cancelled": bool(pkg.registration_cancelled_at),
        "registration_cancelled_at": (pkg.registration_cancelled_at.isoformat()
                                      if pkg.registration_cancelled_at else None),
        "verified_logistics_numbers": verified_waybill_numbers(db, pkg.id) if db is not None else [],
        "duplicate": duplicate,
        "duplicate_info": ({"package_id": pkg.id,
                            "received_at": pkg.received_at.isoformat() if pkg.received_at else None,
                            "staging_location": pkg.staging_location} if duplicate else None),
    }


def range_bounds(range_key: str, now: Optional[datetime] = None) -> Tuple[datetime, Optional[datetime]]:
    """时间范围 → [起, 止) 的裸时间戳边界。

    `received_at` 是 naive 本地时间(写入时用的 datetime.now()),所以这里也用本地时间
    算边界,两边同一把尺子。近 7 天**含今天**共 7 个自然日。
    """
    now = now or datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if range_key == "today":
        return today, None
    if range_key == "yesterday":
        return today - timedelta(days=1), today
    if range_key == "last7":
        return today - timedelta(days=6), None
    raise ValueError(f"不支持的时间范围: {range_key}")


def _package_row(
    r: WarehousePackage, resupply_exception_id: Optional[int] = None
) -> Dict[str, Any]:
    orders = r.matched_orders_json or []
    return {
        "package_id": r.id,
        "logistics_no": r.logistics_no,
        "parent_logistics_no": getattr(r, "parent_logistics_no", None),
        "match_status": r.match_status,
        "matched_orders": orders,
        
        "order_sns": [o.get("order_sn") for o in orders if o.get("order_sn")],
        "staging_location": r.staging_location,
        "arrival_status": r.arrival_status,
        "company": r.company,
        "remark": r.remark,
        "no_source": r.no_source,
        "is_resupply": r.is_resupply,
        "resupply_exception_id": resupply_exception_id,
        "received_by_name": r.received_by_name,
        "label_photo_url": r.label_photo_url,
        "package_photo_url": r.package_photo_url,
        "received_at": r.received_at.isoformat() if r.received_at else None,
    }


def build_package_query(
    db: Session,
    range_key: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    company: Optional[str] = None,
    match_status: Optional[str] = None,
    arrival_status: Optional[str] = None,
    staging_location: Optional[str] = None,
    received_by_name: Optional[str] = None,
    keyword: Optional[str] = None,
    now: Optional[datetime] = None,
):
    """列表与导出共用的筛选拼装 —— 两处必须口径一致,否则导出的和看到的对不上。

    `range_key`(today/yesterday/last7)是收货 H5 页在用的快捷范围,保留兼容;
    桌面页传 date_from / date_to 精确区间。两者都给时以精确区间为准。
    """
    q = db.query(WarehousePackage)

    if date_from is not None or date_to is not None:
        if date_from is not None:
            q = q.filter(WarehousePackage.received_at >= date_from)
        if date_to is not None:
            q = q.filter(WarehousePackage.received_at < date_to)
    elif range_key:
        start, end = range_bounds(range_key, now)
        q = q.filter(WarehousePackage.received_at >= start)
        if end is not None:
            q = q.filter(WarehousePackage.received_at < end)

    if company:
        q = q.filter(WarehousePackage.company == company)
    if match_status:
        q = q.filter(WarehousePackage.match_status == match_status)
    if arrival_status:
        q = q.filter(WarehousePackage.arrival_status == arrival_status)
    if staging_location:
        q = q.filter(WarehousePackage.staging_location == staging_location)
    if received_by_name:
        q = q.filter(WarehousePackage.received_by_name == received_by_name)

    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        
        
        
        q = q.filter(
            WarehousePackage.logistics_no.ilike(kw)
            | WarehousePackage.parent_logistics_no.ilike(kw)
            | cast(WarehousePackage.matched_orders_json, Text).ilike(kw)
        )
    return q


def list_packages(
    db: Session, range_key: Optional[str] = "today", offset: int = 0, limit: int = 20,
    now: Optional[datetime] = None, **filters,
) -> Dict[str, Any]:
    """列出已收包裹,最新的在前。

    ACL 沿用项目惯例(PROJECT_DOCUMENTATION §9.3:能看菜单 = 能看所有人记录),
    不按收货人收窄 —— 现场经常是甲收货乙复核。
    """
    limit = max(1, min(int(limit or 20), 100))
    offset = max(0, int(offset or 0))

    q = build_package_query(db, range_key=range_key, now=now, **filters)
    total = q.count()
    
    rows = (
        q.order_by(WarehousePackage.received_at.desc(), WarehousePackage.id.desc())
        .offset(offset).limit(limit + 1).all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    progress = package_order_progress(db, rows)
    goods = package_goods_progress(db, rows)

    
    
    exc_by_res: Dict[int, int] = {}
    res_ids = [r.resolution_id for r in rows if r.is_resupply and r.resolution_id]
    if res_ids:
        try:
            from purchase_warehouse.exception_center.models import (
                WarehouseExceptionResolution,
            )

            with db.begin_nested():      
                pairs = (
                    db.query(
                        WarehouseExceptionResolution.id,
                        WarehouseExceptionResolution.exception_id,
                    )
                    .filter(WarehouseExceptionResolution.id.in_(res_ids))
                    .all()
                )
            exc_by_res = {rid: eid for rid, eid in pairs}
        except Exception as exc:
            print(f"[pw-receiving] 补发件异常号反查跳过(不影响列表): {exc}")

    return {
        "range": range_key,
        "total": total,
        "has_more": has_more,
        "items": [
            dict(_package_row(r, exc_by_res.get(r.resolution_id)), order_progress=progress[r.id],
                 goods_progress=goods[r.id])
            for r in rows
        ],
    }


ARRIVAL_TEXT = {"normal": "正常", "partial": "部分到货", "damaged": "破损到货"}
MATCH_TEXT = {"matched": "已匹配", "unmatched": "未匹配", "pending": "源库不可达"}

_EXPORT_COLUMNS = (
    ("快递单号", 22), ("采购单", 18), ("归属公司", 12), ("匹配状态", 12),
    ("到货状态", 12), ("收货员", 10), ("收货日期", 20), ("暂存位", 10),
    ("备注", 32), ("面单照片", 40), ("包裹照片", 40),
    ("所属母单号", 22),
    ("采购商品数量进度", 65),
)


def export_packages_xlsx(db: Session, now: Optional[datetime] = None, **filters) -> bytes:
    """按与列表**完全相同**的筛选导出 xlsx。

    走 build_package_query,保证导出的和页面上看到的是同一批 —— 两边各写一套筛选,
    迟早会对不上,而对账单对不上是要出事的。
    """
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    rows = (
        build_package_query(db, now=now, **filters)
        .order_by(WarehousePackage.received_at.desc(), WarehousePackage.id.desc())
        .all()
    )
    goods = package_goods_progress(db, rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "收货记录"

    for i, (title, width) in enumerate(_EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=i, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"

    for r in rows:
        orders = r.matched_orders_json or []
        ws.append([
            r.logistics_no,
            " / ".join(o.get("order_sn") or "" for o in orders),
            r.company or "",
            MATCH_TEXT.get(r.match_status, r.match_status or ""),
            ARRIVAL_TEXT.get(r.arrival_status, r.arrival_status or ""),
            r.received_by_name or "",
            r.received_at.strftime("%Y-%m-%d %H:%M") if r.received_at else "",
            r.staging_location or "",
            r.remark or "",
            r.label_photo_url or "",
            r.package_photo_url or "",
            getattr(r, "parent_logistics_no", None) or "",
            goods_progress_text(goods[r.id]),
        ])
        ws.cell(ws.max_row, len(_EXPORT_COLUMNS)).alignment = Alignment(wrap_text=True, vertical="top")

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def list_staging_locations(db: Session) -> List[Dict[str, Any]]:
    """暂存位名录,按录入顺序 —— 按名字排会把 A10 排到 A2 前面,现场找位置很别扭。"""
    rows = (
        db.query(WarehouseStagingLocation)
        .order_by(WarehouseStagingLocation.id)
        .all()
    )
    return [{"id": r.id, "name": r.name} for r in rows]


def _clean_location_name(name: Optional[str]) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("暂存位名称不能为空")
    if len(cleaned) > 64:
        raise ValueError("暂存位名称最长 64 个字符")
    return cleaned


def create_staging_location(db: Session, name: Optional[str]) -> Dict[str, Any]:
    cleaned = _clean_location_name(name)
    if db.query(WarehouseStagingLocation).filter(
        WarehouseStagingLocation.name == cleaned
    ).first():
        raise ValueError(f"暂存位「{cleaned}」已存在")
    row = WarehouseStagingLocation(name=cleaned)
    db.add(row)
    db.flush()
    return {"id": row.id, "name": row.name}


def update_staging_location(db: Session, location_id: int, name: Optional[str]) -> Dict[str, Any]:
    """改名**只影响之后的新记录**,已登记包裹上的名字是快照,不动。"""
    row = db.get(WarehouseStagingLocation, location_id)
    if row is None:
        raise ValueError("暂存位不存在")
    cleaned = _clean_location_name(name)
    dup = (
        db.query(WarehouseStagingLocation)
        .filter(WarehouseStagingLocation.name == cleaned,
                WarehouseStagingLocation.id != location_id)
        .first()
    )
    if dup:
        raise ValueError(f"暂存位「{cleaned}」已存在")
    row.name = cleaned
    db.flush()
    return {"id": row.id, "name": row.name}


def delete_staging_location(db: Session, location_id: int) -> Dict[str, Any]:
    """删除只是把它从「以后能选的」名单里拿掉,历史记录照旧。

    不检查有没有包裹在用 —— 正因为没有外键、存的是名字快照,删了也不会留下断链。
    这是设计如此,不是漏检。
    """
    row = db.get(WarehouseStagingLocation, location_id)
    if row is None:
        raise ValueError("暂存位不存在")
    name = row.name
    db.delete(row)
    db.flush()
    return {"id": location_id, "name": name}


def retry_pending_matches(
    db: Session, lookup: Optional[Lookup] = None, limit: int = 200
) -> Dict[str, int]:
    """把 `pending`(源库当时不可达)的包裹重查一遍。

    查得到 → matched;确认查无此单 → unmatched;仍不可达 → 保持 pending 等下次。

    ⚠️ **不动 staging_location**:落位是收货员当时实际放货的位置,箱子就在那儿。
    改库里的位置不会让箱子自己搬家,只会让账实不符 —— 状态归状态,位置归位置。
    """
    lookup = lookup or erp_source.fetch_items_by_logistics
    candidate_ids = (
        db.query(WarehousePackage.id)
        .filter(WarehousePackage.match_status == "pending")
        .filter(WarehousePackage.registration_cancelled_at.is_(None))
        .order_by(WarehousePackage.id)
        .limit(limit)
        .all()
    )
    scanned = promoted = 0
    for (package_id,) in candidate_ids:
        
        pkg = (db.query(WarehousePackage).filter(WarehousePackage.id == package_id)
               .populate_existing().with_for_update().one_or_none())
        if pkg is None or pkg.match_status != "pending":
            continue
        from .procurement_links import has_explicit_scope
        if has_explicit_scope(pkg) or pkg.no_source == "internal":
            continue
        scanned += 1
        status, orders = _resolve_package_match(lookup, package_lookup_numbers(pkg))
        if status == "pending":
            continue
        pkg.match_status = status
        pkg.matched_orders_json = orders
        if not pkg.logistics_company:
            pkg.logistics_company = erp_source.unique_logistics_company(orders)
        
        if status == "matched" and not pkg.company:
            pkg.company = SOURCE_COMPANY
        promoted += 1
    db.commit()
    return {"scanned": scanned, "promoted": promoted,
            "still_pending": scanned - promoted}


