"""结束本次质检并交接异常；质检终态与异常结案各自独立。"""
from datetime import datetime
import json
import logging

from sqlalchemy import and_, case, func, or_, tuple_
from sqlalchemy.orm import Session

from .models import WarehouseQcItem, WarehouseQcReviewEvent

logger = logging.getLogger(__name__)
TERMINATED = "已终止"
STOPPABLE = ("待质检", "质检中", "待运营确认", "运营驳回", "挂起")


def finished_package_ids(db: Session):
    """有终止货品且其余货品均检完的箱子，不再占取件/加急待办。"""
    I = WarehouseQcItem
    return (db.query(I.package_id).filter(I.package_id.isnot(None))
            .group_by(I.package_id)
            .having(func.max(case((I.status == TERMINATED, 1), else_=0)) == 1,
                    func.max(case((I.status.notin_((TERMINATED, "质检完成")), 1),
                                  else_=0)) == 0))


def detail(db: Session, unit_id: int):
    event = (db.query(WarehouseQcReviewEvent)
             .filter_by(unit_id=unit_id, action="terminate")
             .order_by(WarehouseQcReviewEvent.id.desc()).first())
    if event is None:
        return None
    return {
        "reason": event.reason,
        "by_name": event.actor_name,
        "at": event.created_at.isoformat(),
    }


def exceptions(db: Session, rows):
    """只读候选；已关联的历史已关闭异常也保留，不为结束质检重复建单。"""
    from purchase_warehouse.exception_center.models import WarehouseException

    ids = {r.exception_id for r in rows if r.exception_id}
    keys = {(r.order_sn, r.sku) for r in rows if not r.exception_id and r.order_sn and r.sku}
    if not ids and not keys:
        return []
    found = (db.query(WarehouseException).filter(or_(
        WarehouseException.id.in_(ids),
        and_(WarehouseException.status != "已关闭",
             tuple_(WarehouseException.order_sn, WarehouseException.sku).in_(keys)),
    )).order_by(WarehouseException.id).all())
    result = []
    for row in rows:
        exc = next((e for e in found if e.id == row.exception_id), None)
        if not row.exception_id:
            exc = next((e for e in found if e.status != "已关闭"
                        and (e.order_sn, e.sku) == (row.order_sn, row.sku)), None)
        if exc is not None:
            result.append({
                "id": exc.id, "sku": exc.sku, "order_sn": exc.order_sn,
                "status": exc.status, "owner_name": exc.owner_name,
                "owner_user_id": exc.owner_user_id, "detail": exc.exception_detail,
                "scope_quantity": coverage_quantity(row, exc),
                "quantity_exception": exc.quantity_exception, "qc_item_id": row.id,
            })
    return result


def coverage_quantity(row, exc):
    """只能使用本到货行的实报数；同 PO/SKU 的其它包裹不算关联证据。"""
    if row.exception_id == exc.id and row.exception_quantity is not None:
        return row.exception_quantity
    
    if (exc.source_type == "qc" and exc.source_ref == row.id
            and exc.exception_type in ("错货", "质量不良")
            and "追加]" not in (exc.exception_detail or "")):
        return exc.quantity_exception
    return None


def terminate(db: Session, unit_id: int, req, user):
    from . import service
    from auth.models import User
    from purchase_warehouse.exception_center.models import WarehouseException
    from purchase_warehouse.exception_center.service import notify_exception_owner
    from purchase_warehouse.receiving.models import WarehousePackage

    unit = service._lock_unit(db, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    rows = (db.query(WarehouseQcItem).filter_by(unit_id=unit.id)
            .order_by(WarehouseQcItem.id).populate_existing().all())
    if unit.status == TERMINATED:
        linked = exceptions(db, rows)
        exc = next((e for e in linked if e["qc_item_id"] == req.qc_item_id),
                   linked[0] if linked else {})
        return {**service._unit_brief(unit), "already_terminated": True,
                "termination": detail(db, unit.id), "exceptions": linked,
                "exception_id": exc.get("id"), "exception_status": exc.get("status"),
                "owner_name": exc.get("owner_name")}
    reason = req.reason.strip()
    if not reason:
        raise ValueError("请填写结束原因")
    if unit.status not in STOPPABLE or unit.board_no or unit.board_loaded_at:
        raise ValueError("仅未完成、未上板的质检可结束；已完成或进入后续流程的记录不可结束")
    row = next((r for r in rows if r.id == req.qc_item_id), None)
    if row is None:
        raise ValueError("请选择本次质检中的异常货品")
    scope = {s.qc_item_id: s.quantity for s in req.scope}
    if len(scope) != len(req.scope) or set(scope) != {r.id for r in rows}:
        raise ValueError("到货范围已变化，请重新打开并逐项核对全部包裹和子件")
    for item in rows:
        if item.quantity_actual is not None and scope[item.id] != item.quantity_actual:
            raise ValueError(f"{item.sku} 的结束数量与本次实收数量不一致，请先核对")

    
    with db.begin_nested():
        if req.exception is not None:
            if req.exception.kind == "数量":
                raise ValueError("少货/多货记录不能代替本次实物的异常，请核对错货或质量不良范围")
            owner = db.get(User, req.exception.owner_user_id)
            if owner is None or not owner.is_active:
                raise ValueError("异常处理人不存在或已停用，请重新选择")
            payload = req.exception.model_dump()
            payload.update(owner_name=owner.full_name or owner.username, choice="继续")
            if service.report_exception(db, row.id, payload, user, notify=False) is None:
                raise ValueError("异常单未创建，本次质检尚未结束，请重试")
        linked = {}
        totals = {}
        for item in rows:
            exc = (db.query(WarehouseException).filter_by(id=item.exception_id)
                   .with_for_update().populate_existing().one_or_none()) if item.exception_id else None
            if exc is None and not item.exception_id:
                exc = (db.query(WarehouseException)
                       .filter_by(source_type="qc", source_ref=item.id,
                                  order_sn=item.order_sn, sku=item.sku)
                       .order_by(WarehouseException.id.desc()).with_for_update().first())
                if exc is not None:
                    item.exception_id = exc.id
            if exc is None:
                raise ValueError(f"{item.sku} 尚未关联本次到货的异常，请先报异常；只影响部分子件时可暂停整套")
            if (exc.sku, exc.order_sn) != (item.sku, item.order_sn):
                raise ValueError("异常单与本次质检货品不一致")
            covered = coverage_quantity(item, exc)
            if covered is None or covered != scope[item.id]:
                raise ValueError(f"{item.sku} 异常范围未覆盖本次 {scope[item.id]} 件，请先核对本到货行的异常数量")
            if exc.status != "已关闭":
                owner = db.get(User, exc.owner_user_id) if exc.owner_user_id else None
                if owner is None or not owner.is_active:
                    raise ValueError("异常单处理人未指定或已停用，请先到异常台重新指定")
            linked[exc.id] = exc
            totals[exc.id] = totals.get(exc.id, 0) + scope[item.id]
        for exc_id, quantity in totals.items():
            other_rows = db.query(WarehouseQcItem).filter(
                WarehouseQcItem.exception_id == exc_id,
                ~WarehouseQcItem.id.in_(scope),
            ).all()
            reserved = sum(coverage_quantity(r, linked[exc_id]) or 0 for r in other_rows)
            if quantity + reserved > linked[exc_id].quantity_exception:
                raise ValueError(f"异常 #{exc_id} 的数量不足以覆盖这些到货，请先在异常台核对，不能重复占用同一批数量")
        if req.draft is not None:
            service.save_unit_evidence(unit, req.draft.model_dump(exclude_unset=True))
        now = datetime.now()
        if not service._record_review_event(
            db, unit, action="terminate", user=user, via="web", at=now, reason=reason
        ):
            raise ValueError("结束记录保存失败，本次质检尚未结束，请重试")
        card_ids = service._sent_card_ids(unit)
        service._deactivate_review_msg(db, unit)
        unit.status = TERMINATED
        unit.qc_user_id, unit.qc_user_name = service._who(user)
        unit.updated_at = now
        for item in rows:
            item.quantity_actual = scope[item.id]
            item.exception_quantity = scope[item.id]
            item.status = TERMINATED
        from .quantity_operations import mark_exception_disposition
        mark_exception_disposition(db, rows, unit.id, user)
        db.flush()

    messages = []
    for exc in linked.values():
        if exc.status == "已关闭":
            continue
        try:
            with db.begin_nested():
                msg = notify_exception_owner(db, exc, operator_id=user.id)
                if msg is not None:
                    locations = []
                    for item in rows:
                        if item.exception_id == exc.id:
                            pkg = db.get(WarehousePackage, item.package_id) if item.package_id else None
                            locations.append(f"{item.logistics_no or item.package_id} · {scope[item.id]} 件 · 收货暂存位 "
                                             + ((pkg.staging_location or "位置待现场核实") if pkg else "位置待现场核实"))
                    msg.title = f"质检已结束，待异常处理：{unit.target_sku}"
                    msg.content = (f"- 本次质检已结束，已移出质检待办，实物仍需处理。\n"
                                   f"- 结束原因：{reason}\n- 操作人：{unit.qc_user_name}\n"
                                   f"- 到货范围：{'；'.join(locations)}\n"
                                   f"- 请继续处理异常 #{exc.id}，执行完成后提交结案复核。\n" + msg.content)
                    db.flush()
                    messages.append(msg)
        except Exception:
            logger.exception("qc.termination.notice_failed unit=%s exception=%s", unit.id, exc.id)
    first = linked[row.exception_id]
    return {
        **service._unit_brief(unit), "termination": detail(db, unit.id),
        "exceptions": exceptions(db, rows),
        "exception_id": first.id, "exception_status": first.status,
        "owner_name": first.owner_name,
        "notification_created": bool(messages), "notification_count": len(messages),
        "message": messages[0] if messages else None, "messages": messages,
        "card_message_ids": card_ids,
    }


def push_notice(message_id: int):
    """发送异常负责人通知，发前核验 OPS 机器人名称。"""
    import database
    import lark_oapi as lark
    from auth.models import User
    from feishu.ops_client import EXPECTED_BOT_NAME, _build_ops_client
    from feishu.service import send_post
    from feishu.user_map import get_feishu_uid
    from messages.models import Message
    from messages.router import _build_feishu_post

    if database.SessionLocal is None:
        return
    with database.SessionLocal() as db:
        try:
            msg = db.query(Message).filter_by(id=message_id).with_for_update().one_or_none()
            if msg is None or not msg.is_active or msg.feishu_pushed_at:
                return
            client = _build_ops_client(timeout=10)
            request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
                       .uri("/open-apis/bot/v3/info")
                       .token_types({lark.AccessTokenType.TENANT}).build())
            response = client.request(request)
            info = json.loads(response.raw.content)
            if info.get("code") != 0 or (info.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
                raise ValueError("OPS 机器人身份核验失败")
            owner = (db.query(User).filter(User.id.in_(msg.recipient_ids or []),
                                          User.is_active.is_(True)).one_or_none())
            uid = get_feishu_uid(owner.username) if owner is not None else None
            if not uid:
                raise ValueError("异常处理人未匹配飞书账号")
            result = send_post(uid, _build_feishu_post(msg),
                               receive_id_type="user_id", client=client)
            if not result.get("ok"):
                raise ValueError("飞书发送未成功")
            msg.feishu_pushed_at = datetime.now()
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("qc.termination.feishu_failed message_id=%s", message_id)
