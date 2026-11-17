"""组装反馈质检核对后的短缺登记；原作业只读，新事实单独留来源和幂等凭据。"""
from datetime import datetime
from hashlib import sha256
import json
import logging
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from .models import WarehouseAssemblyExceptionReport as Report, WarehouseQcItem, WarehouseQcUnit

logger = logging.getLogger(__name__)


class ReportConflict(ValueError):
    def __init__(self, code, message, reports=None, legacy_exceptions=None):
        super().__init__(message)
        self.detail = {"code": code, "message": message}
        if reports is not None:
            self.detail["reports"] = reports
        if legacy_exceptions is not None:
            self.detail["related_legacy_exceptions"] = legacy_exceptions


def missing_report_table(exc):
    """旧独立模块/旧测试未建新增表时可只读降级；其它数据库错误不得伪装成零。"""
    original = getattr(exc, "orig", exc)
    code = getattr(original, "pgcode", None) or getattr(original, "sqlstate", None)
    message = str(original).lower()
    return (Report.__tablename__ in message and
            (code == "42P01" or "no such table" in message or "doesn't exist" in message))


def _receipt(report, exc, *, existing=False):
    return {"report_id": report.id, "exception_id": report.exception_id,
        "unit_id": report.unit_id, "inspection_round": report.inspection_round,
        "assembly_round_id": report.assembly_round_id, "board_no": report.board_no,
        "source_label": "原质检记录；组装记录未关联" if report.assembly_round_id is None else "原质检及组装记录",
        "child_sku": report.child_sku, "order_sn": report.order_sn, "item_id": report.item_id,
        "missing_quantity": report.missing_quantity, "affected_sets": report.affected_sets,
        "reported_by": report.reported_by, "reported_by_name": report.reported_by_name,
        "reported_at": report.reported_at.isoformat(), "exception_status": exc.status if exc else None,
        "owner_user_id": exc.owner_user_id if exc else None,
        "owner_name": exc.owner_name if exc else None, "owner_role": exc.owner_role if exc else None,
        "existing": existing, "notification_status": "created" if report.notification_created else "not_created"}


def reports_for_units(db, unit_ids):
    """一条批量只读查询，保留来源原始数量，不从异常主票现有总数反推。"""
    from purchase_warehouse.exception_center.models import WarehouseException

    ids = sorted(set(unit_ids))
    if not ids:
        return {}
    try:
        with db.begin_nested():
            rows = (db.query(Report, WarehouseException)
                    .outerjoin(WarehouseException, WarehouseException.id == Report.exception_id)
                    .filter(Report.unit_id.in_(ids)).order_by(Report.id).all())
    except (OperationalError, ProgrammingError) as exc:
        if not missing_report_table(exc):
            raise
        return {uid: [] for uid in ids}
    out = {uid: [] for uid in ids}
    for report, exc in rows:
        out[report.unit_id].append(_receipt(report, exc))
    return out


def _payload(req):
    value = req.model_dump(mode="json")
    value["child_sku"] = value["child_sku"].strip()
    value["order_sn"] = value["order_sn"].strip()
    value["exception_detail"] = (value["exception_detail"] or "").strip() or None
    for key in ("known_report_ids", "known_legacy_exception_ids"):
        value[key] = sorted(value[key])
        if len(set(value[key])) != len(value[key]):
            raise ValueError("已有异常清单不能重复，请刷新核对")
    fingerprint = sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":")).encode()).hexdigest()
    return value, fingerprint


def _prior_request(db, unit_id, request_id, user, fingerprint=None):
    from purchase_warehouse.exception_center.models import WarehouseException

    report = db.query(Report).filter_by(request_id=str(request_id)).one_or_none()
    if report is None:
        return None
    if report.reported_by != user.id:
        raise PermissionError("这次登记由其他质检账号操作，请查看原批次已有异常")
    if report.unit_id != unit_id or (fingerprint is not None and report.payload_sha256 != fingerprint):
        raise ReportConflict("request_conflict", "这次登记凭据已用于其它内容，请先查看原登记结果")
    return _receipt(report, db.get(WarehouseException, report.exception_id), existing=True)


def request_status(db, unit_id, request_id, user):
    from .service import _lock_unit

    result = _prior_request(db, unit_id, str(UUID(str(request_id))), user)
    if result is None:
        
        
        if _lock_unit(db, unit_id) is None:
            raise LookupError("原质检记录不存在")
        result = _prior_request(db, unit_id, str(UUID(str(request_id))), user)
    if result is None:
        raise LookupError("目前尚未查到这次登记，请保留原凭据和内容重试，不要另报")
    return result


def _owner(db, user_id):
    from auth.models import User

    row = (db.query(User.id, User.full_name, User.username)
           .filter(User.id == user_id, User.is_active.is_(True)).one_or_none())
    if row is None:
        raise ValueError("处理负责人不存在或已停用，请重新选择")
    return {"user_id": row.id, "name": row.full_name or row.username}


def _children(db, unit):
    """只认原单元配方及原明细中的 PO 证据，不去全库按同 SKU 找采购单。"""
    from .source import fetch_items_by_order_sn

    items = db.query(WarehouseQcItem).filter_by(unit_id=unit.id).all()
    children, source_unreachable = [], False
    cache = {}
    spec = list(unit.combo_children_json or [])
    for child in spec:
        sku = child.get("sku")
        orders = list(dict.fromkeys(sn.strip() for sn in child.get("order_sns") or []
                                   if isinstance(sn, str) and sn.strip()))
        own_rows = [row for row in items if row.sku == sku]
        if not orders:
            orders = list(dict.fromkeys(row.order_sn for row in own_rows if row.order_sn))
        source = child.get("source") or ("purchased" if orders else "unknown")
        reason = None
        if source != "purchased":
            reason = "库存来源子件请先核对库存差异，本入口只登记采购子件短缺" if source == "stock" else "原配方未确认采购来源，请先核对"
        elif not orders:
            reason = "原配方和本轮明细均无明确采购单，不能按同款猜选采购来源"
        elif sum(entry.get("sku") == sku for entry in spec) != 1:
            reason = "原配方中该子件重复，请先核对对应关系"
        candidates = []
        if reason is None:
            for sn in orders:
                if sn not in cache:
                    try:
                        cache[sn] = fetch_items_by_order_sn(sn)
                    except Exception:
                        cache[sn] = None
                        source_unreachable = True
                if cache[sn] is None:
                    reason = "采购资料暂时无法读取，请稍后重试；未登记异常"
                    continue
                candidates.extend({"order_sn": row["order_sn"], "item_id": row["item_id"],
                    "sku": row["sku"], "product_name": row.get("product_name")}
                    for row in cache[sn] if row.get("order_sn") == sn and row.get("sku") == sku
                    and (not unit.plan_sn or row.get("plan_sn") == unit.plan_sn)
                    and (unit.plan_sn or any(item.order_sn == sn and item.item_id == row.get("item_id")
                                             for item in own_rows))
                    and (not any(item.order_sn == sn for item in own_rows)
                         or row.get("item_id") in {item.item_id for item in own_rows if item.order_sn == sn})
                    and type(row.get("item_id")) is int and row["item_id"] > 0)
            if not candidates and reason is None:
                reason = "原采购单中未找到该子件明细，请核对；不自动换到其它采购单"
        rate = child.get("rate")
        children.append({"sku": sku, "product_name": child.get("product_name") or
            next((row.product_name for row in own_rows if row.product_name), None),
            "rate": rate if type(rate) is int and rate > 0 else None, "source": source,
            "order_sns": orders, "can_report": reason is None, "blocked_reason": reason,
            "purchase_items": candidates})
    return children, source_unreachable


def _rounds(db, unit):
    from purchase_warehouse.assembly.service import exception_rounds_for_unit

    try:
        with db.begin_nested():
            return exception_rounds_for_unit(db, unit)
    except Exception:
        logger.warning("qc.assembly_exception.rounds_unavailable unit=%s", unit.id, exc_info=True)
        raise ValueError("组装历史暂时无法读取，请稍后重试；未登记异常")


def _related_legacy_exceptions(db, unit, new_exception_ids):
    """仅按原明细引用找旧单；旧主票数量可能跨批次/类型，不当成本轮短缺事实。"""
    from sqlalchemy import or_
    from purchase_warehouse.exception_center.models import WarehouseException
    from purchase_warehouse.exception_center.service import exception_kinds

    items = db.query(WarehouseQcItem).filter_by(unit_id=unit.id).all()
    if not items:
        return []
    ids = {row.id for row in items}
    linked = {row.exception_id for row in items if row.exception_id}
    query = (db.query(WarehouseException).filter(or_(WarehouseException.id.in_(linked),
        (WarehouseException.source_type == "qc") & WarehouseException.source_ref.in_(ids)))
        .order_by(WarehouseException.id))
    out = []
    for exc in query.all():
        if exc.id in new_exception_ids:
            continue
        kinds, _ = exception_kinds(exc)
        if not set(kinds) & {"少货", "数量不符"}:
            continue
        matches = [row for row in items if (row.exception_id == exc.id or
                   (exc.source_type == "qc" and row.id == exc.source_ref))
                   and row.sku == exc.sku and row.order_sn == exc.order_sn]
        identities = sorted({(row.sku, row.order_sn, row.item_id) for row in matches},
                            key=lambda identity: (identity[0] or "", identity[1] or "", identity[2] or 0))
        for sku, order_sn, item_id in identities:
            out.append({"exception_id": exc.id, "sku": sku, "order_sn": order_sn, "item_id": item_id,
                "recorded_item_id": exc.item_id,
                "qc_item_ids": [row.id for row in matches if (row.sku, row.order_sn, row.item_id) == (sku, order_sn, item_id)],
                "quantity_recorded": exc.quantity_exception,
                "quantity_label": f"旧异常单记录 {exc.quantity_exception} 件，可能含其他批次或类型，不代表本次短缺",
                "exception_type": exc.exception_type, "exception_detail": exc.exception_detail,
                "reported_by": exc.reported_by, "reported_by_name": None,
                "reported_by_label": "历史登记人未留姓名快照",
                "reported_at": exc.reported_at.isoformat() if exc.reported_at else None,
                "owner_user_id": exc.owner_user_id, "owner_name": exc.owner_name,
                "owner_role": exc.owner_role, "status": exc.status})
    return out


def context(db, unit_id, user, *, inspection_round=None, assembly_round_id=None):
    from .service import exception_assignees
    from .procurement import pending_review
    from purchase_warehouse.inbound.models import WarehouseInboundRecord

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise LookupError("原质检记录不存在")
    if inspection_round is not None and inspection_round != unit.inspection_round:
        raise ReportConflict("round_changed", "原质检轮次不一致，请返回原记录核对")
    rounds, incomplete = _rounds(db, unit)
    selected = next((row for row in rounds if row["id"] == assembly_round_id), None)
    if assembly_round_id is None and len(rounds) == 1 and not incomplete:
        selected = rounds[0]
    reason = None
    procurement_review = pending_review(db, unit.id)
    if unit.kind != "combo" or unit.status != "质检完成":
        reason = "仅已通过质检的原组合品记录可登记组装后短缺；不重开原作业"
    elif procurement_review:
        reason = "原采购归属已更正或待核实，历史报告保留；请核对真实采购货品后再登记新短缺"
    elif selected is None and (assembly_round_id is not None or rounds):
        reason = ("该组装轮次的货品关联无法核实，请返回原记录核对，不替换为最新一轮"
                  if assembly_round_id is not None else "请选择可核实的原组装轮次")
    children, unreachable = _children(db, unit)
    if not children and reason is None:
        reason = "原组合品配套资料为空，请先核对"
    owners = exception_assignees(db, unit_id)
    qc_id = unit.qc_started_by or unit.qc_user_id
    if qc_id:
        try:
            qc = _owner(db, qc_id)
            owners["suggested"].insert(0, {**qc, "role": "qc", "from": "原批次质检"})
        except ValueError:
            pass
    all_reports = reports_for_units(db, [unit.id])[unit.id]
    legacy = _related_legacy_exceptions(db, unit, {row["exception_id"] for row in all_reports})
    reports = [row for row in all_reports
               if row["inspection_round"] == unit.inspection_round]
    if selected:
        reports = [row for row in reports if row["assembly_round_id"] in (None, selected["id"])]
    
    inbound_qty = db.query(func.sum(WarehouseInboundRecord.good_num)).filter_by(unit_id=unit.id).scalar()
    return {"unit": {"id": unit.id, "inspection_round": unit.inspection_round,
            "target_sku": unit.target_sku, "target_product_name": unit.target_product_name,
            "plan_sn": unit.plan_sn, "status": unit.status, "qc_user_name": unit.qc_user_name,
            "qc_at": unit.qc_at.isoformat() if unit.qc_at else None,
            "inbound_quantity": int(inbound_qty) if inbound_qty is not None else None},
        "registrar": {"user_id": user.id, "name": user.full_name or user.username},
        "can_report": reason is None, "blocked_reason": reason,
        "procurement_review": procurement_review,
        "assembly_rounds": rounds, "assembly_rounds_incomplete": incomplete,
        "requested_assembly_round_id": assembly_round_id,
        "assembly_round_id": selected["id"] if selected else None,
        "assembly_round_unlinked": selected is None and reason is None,
        "children": children, "source_unreachable": unreachable,
        "owner_options": owners, "owner_roles": ["qc", "ops", "purchase"], "reports": reports,
        "related_legacy_exceptions": legacy}


def create_report(db, unit_id, req, user):
    """See the collaboration README for environment and data scope."""
    from .service import _lock_unit
    from purchase_warehouse.exception_center.schemas import ExceptionCreateRequest
    from purchase_warehouse.exception_center.service import create_exception, notify_exception_owner

    payload, fingerprint = _payload(req)
    prior = _prior_request(db, unit_id, payload["request_id"], user, fingerprint)
    if prior is not None:
        return prior, None
    unit = _lock_unit(db, unit_id)
    if unit is None:
        raise LookupError("原质检记录不存在")
    
    prior = _prior_request(db, unit_id, payload["request_id"], user, fingerprint)
    if prior is not None:
        return prior, None
    info = context(db, unit_id, user, inspection_round=req.inspection_round,
                   assembly_round_id=req.assembly_round_id)
    if not info["can_report"]:
        raise ValueError(info["blocked_reason"])
    if info["assembly_round_id"] != req.assembly_round_id:
        raise ReportConflict("round_changed", "已有可核实的原组装轮次，请选择后再登记")
    child = next((child for child in info["children"] if child["sku"] == payload["child_sku"]), None)
    if child is None or not child["can_report"]:
        raise ValueError(child["blocked_reason"] if child else "请选择原组合品中的真实采购子件")
    selected = next((row for row in child["purchase_items"] if
                    (row["order_sn"], row["item_id"]) == (payload["order_sn"], payload["item_id"])), None)
    if selected is None:
        raise ValueError("该采购明细不属于原轮次所选子件，请重新核对；未登记异常")
    owner = _owner(db, req.owner_user_id)
    existing = [row for row in info["reports"] if
                (row["child_sku"], row["order_sn"], row["item_id"]) ==
                (payload["child_sku"], payload["order_sn"], payload["item_id"])]
    legacy = [row for row in info["related_legacy_exceptions"] if
              (row["sku"], row["order_sn"], row["item_id"]) ==
              (payload["child_sku"], payload["order_sn"], payload["item_id"])]
    if (existing or legacy) and (not req.confirmed_additional
            or set(req.known_report_ids) != {row["report_id"] for row in existing}
            or set(req.known_legacy_exception_ids) != {row["exception_id"] for row in legacy}):
        raise ReportConflict("existing_reports", "该子件已有相关异常，请先核对；只有原已报之外的新短缺才另报", existing, legacy)
    if not (existing or legacy) and (req.confirmed_additional or req.known_report_ids or req.known_legacy_exception_ids):
        raise ReportConflict("existing_reports", "已有异常清单已变化，请重新核对原轮次", existing, legacy)
    actual = (db.query(WarehouseQcItem).filter_by(unit_id=unit.id, sku=payload["child_sku"],
              order_sn=payload["order_sn"], item_id=payload["item_id"]).order_by(WarehouseQcItem.id).first())
    round_info = next((row for row in info["assembly_rounds"] if row["id"] == req.assembly_round_id), None)
    assembly_source = (f"原组装轮次 #{req.assembly_round_id}，板 {round_info['board_no']}"
                       if round_info else "组装记录未关联，不推测板号或组装轮次")
    detail = (f"组装反馈后由质检核对登记；原质检记录 #{unit.id}（质检轮次 {unit.inspection_round}），"
              f"{assembly_source}；"
              f"子件 {payload['child_sku']} 实际新增短缺 {req.missing_quantity} 件。")
    if req.affected_sets is not None:
        detail += f"少装 {req.affected_sets} 套；原配比每套 {child['rate'] if child['rate'] is not None else '未确认'} 件，不以套数推算缺件。"
    if payload["exception_detail"]:
        detail += "\n" + payload["exception_detail"]
    message = None
    try:
        with db.begin_nested():
            
            exc = create_exception(db, ExceptionCreateRequest(
                source_type="assembly", source_ref=None,
                sku=payload["child_sku"], product_name=selected.get("product_name") or child["product_name"],
                order_sn=payload["order_sn"], item_id=req.item_id, quantity_exception=req.missing_quantity,
                exception_type="少货", exception_detail=detail, photos=req.photos,
                owner_role=req.owner_role, owner_user_id=owner["user_id"], owner_name=owner["name"]), user)
            report = Report(request_id=payload["request_id"], payload_sha256=fingerprint,
                unit_id=unit.id, inspection_round=unit.inspection_round,
                assembly_round_id=req.assembly_round_id, board_no=round_info["board_no"] if round_info else None,
                child_sku=payload["child_sku"], order_sn=payload["order_sn"], item_id=req.item_id,
                qc_item_id=actual.id if actual else None, missing_quantity=req.missing_quantity,
                affected_sets=req.affected_sets, exception_id=exc.id, reported_by=user.id,
                reported_by_name=(user.full_name or user.username), reported_at=datetime.now(),
                payload_json=payload, context_json={"unit": info["unit"], "child": child,
                    "assembly_round": round_info, "acknowledged_legacy_exceptions": legacy}, notification_created=False)
            db.add(report)
            db.flush()
            try:
                with db.begin_nested():
                    message = notify_exception_owner(db, exc, operator_id=user.id)
                    if message is not None:
                        message.title = f"组装发现短缺待处理：{payload['child_sku']}"
                        report.notification_created = True
                        db.flush()
            except Exception:
                message = None
                report.notification_created = False
                logger.warning("qc.assembly_exception.notice_failed report=%s", report.id, exc_info=True)
            db.flush()
    except IntegrityError:
        prior = _prior_request(db, unit_id, payload["request_id"], user, fingerprint)
        if prior is None:
            raise
        return prior, None
    return _receipt(report, exc), message
