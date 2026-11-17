"""Procurement logistics records only: no notices, package links or business API calls."""
from datetime import datetime
from hashlib import sha256
import json

from sqlalchemy.exc import IntegrityError

from auth.utils import is_admin
from purchase_warehouse.waybills import normalize_waybill
from . import handoffs
from .models import WarehouseResupplyShipment as Shipment, WarehouseResupplyLogisticsEvent as Event

LIMIT = 200
HISTORY_LIMIT = 500


class LogisticsConflict(ValueError):
    pass


def managed(res):
    return (getattr(res, "resupply_logistics_revision", None) or 0) > 0


def _name(user):
    return user.full_name or user.username


def _can_write(exc, user):
    return is_admin(user) or exc.owner_user_id == user.id


def _can_read(db, exc, user):
    if _can_write(exc, user):
        return True
    from portal.router import get_user_visible_menu_keys
    try:
        return bool(set(get_user_visible_menu_keys(user, db) or []) & {
            "warehouse_exception", "warehouse_qc", "warehouse_inbound", "warehouse_admin"})
    except Exception:
        return False


def _snapshot(row):
    return {key: getattr(row, key) for key in ("tracking_no", "note", "quantity", "cancelled")}


def _row(row):
    return {"id": row.id, **_snapshot(row),
        "created_by": {"id": row.created_by, "name": row.created_by_name}, "created_at": row.created_at.isoformat(),
        "updated_by": {"id": row.updated_by, "name": row.updated_by_name}, "updated_at": row.updated_at.isoformat()}


def _legacy(value, full):
    if not value:
        return {"value": None, "kind": "empty", "label": "旧记录未填补发物流"}
    if value == "下次采购补发":
        return {"value": value, "kind": "note", "label": "旧补发说明；不作为真实运单或已到货依据"}
    try:
        number = normalize_waybill(value)
        return {"value": number, "kind": "number", "label": "旧填写号码，未核验；不是已到货或质检依据"}
    except ValueError:
        return {"value": value if full else None, "kind": "unconfirmed", "label": "旧记录另有未确认说明，不作为真实运单"}


def context(db, rid, user):
    exc, res, _ = handoffs.lock_resolution(db, rid)
    if not _can_read(db, exc, user):
        raise PermissionError("无权查看此条补发物流")
    rows = db.query(Shipment).filter_by(resolution_id=rid).order_by(Shipment.id).limit(LIMIT + 1).all()
    events = db.query(Event).filter_by(resolution_id=rid).order_by(Event.id.desc()).limit(HISTORY_LIMIT + 1).all()
    cut = len(rows) > LIMIT or len(events) > HISTORY_LIMIT
    return {"current_user": {"id": user.id, "name": _name(user)},
        "resolution": {"id": res.id, "exception_id": exc.id, "order_sn": exc.order_sn, "sku": exc.sku,
            "product_name": exc.product_name, "quantity": res.quantity, "resupply_decision": res.resupply_decision,
            "status": res.status, "exception_status": exc.status},
        "revision": res.resupply_logistics_revision or 0, "managed": managed(res), "can_write": _can_write(exc, user),
        "read_only_reason": None if _can_write(exc, user) else "只有原异常当前负责人或管理员可补物流资料",
        "rows": [_row(row) for row in rows[:LIMIT]], "legacy_reference": _legacy(res.resupply_tracking_no, _can_write(exc, user)),
        "history": [{"id": event.id, "shipment_id": event.shipment_id, "action": event.action, "revision": event.revision,
            "changed": event.changed, "actor": {"id": event.actor_id, "name": event.actor_name}, "at": event.recorded_at.isoformat(),
            "before": event.before_json, "after": event.after_json} for event in reversed(events[:HISTORY_LIMIT])],
        "truncated": cut, "warnings": ["当前仅显示部分物流资料及历史，请核对原记录"] if cut else []}


def _digest(rid, req):
    value = {"resolution_id": rid, **req.model_dump(mode="json")}
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _replay(event, rid, user, digest=None):
    if event.resolution_id != rid or event.actor_id != user.id or (digest is not None and event.payload_sha256 != digest):
        raise LogisticsConflict("此操作凭据已用于不同内容或账号，请核对原操作")
    return {**event.receipt_json, "existing": True}


def act(db, rid, req, user):
    
    exc, res, _ = handoffs.lock_resolution(db, rid)
    digest = _digest(rid, req)
    previous = db.query(Event).filter_by(request_id=str(req.request_id)).one_or_none()
    if previous:
        return _replay(previous, rid, user, digest)
    if not _can_write(exc, user):
        raise PermissionError("只有原异常当前负责人或管理员可补物流资料")
    if req.expected_revision != (res.resupply_logistics_revision or 0):
        raise LogisticsConflict("物流资料已更新，请重新读取核对；填写内容无需丢弃")
    row = None
    if req.action != "create":
        row = db.query(Shipment).filter_by(id=req.shipment_id, resolution_id=rid).populate_existing().with_for_update().one_or_none()
        if row is None:
            raise LookupError("原物流记录不存在或不属于此条意见")
    values = None
    if req.action in ("create", "correct"):
        number = req.tracking_no.strip() if req.tracking_no else None
        if number:
            try:
                number = normalize_waybill(number)
            except ValueError:
                raise ValueError("运单号格式无法识别；说明请填下方说明栏，号码未知可留空")
        values = {"tracking_no": number or None, "note": (req.note or "").strip() or None, "quantity": req.quantity}
        if number:
            duplicate = db.query(Shipment.id).filter(Shipment.resolution_id == rid, Shipment.tracking_no == number)
            if row is not None:
                duplicate = duplicate.filter(Shipment.id != row.id)
            if duplicate.first():
                raise LogisticsConflict("这条意见已有相同运单记录；取消后请恢复原行，不重复新增")
    before = _snapshot(row) if row is not None else None
    now = datetime.now()
    try:
        with db.begin_nested():
            if row is None:
                row = Shipment(resolution_id=rid, **values, cancelled=False,
                    created_by=user.id, created_by_name=_name(user), created_at=now,
                    updated_by=user.id, updated_by_name=_name(user), updated_at=now)
                db.add(row)
            elif values is not None:
                for key, value in values.items():
                    setattr(row, key, value)
            else:
                row.cancelled = req.action == "cancel"
            after = _snapshot(row)
            changed = before != after
            if changed:
                row.updated_by, row.updated_by_name, row.updated_at = user.id, _name(user), now
                res.resupply_logistics_revision = (res.resupply_logistics_revision or 0) + 1
            db.flush()
            receipt = {"ok": True, "request_id": str(req.request_id), "resolution_id": rid, "shipment_id": row.id,
                "revision": res.resupply_logistics_revision or 0, "managed": managed(res), "changed": changed, "existing": False}
            db.add(Event(resolution_id=rid, shipment_id=row.id, request_id=str(req.request_id), payload_sha256=digest,
                action=req.action, revision=receipt["revision"], changed=changed, actor_id=user.id, actor_name=_name(user),
                recorded_at=now, before_json=before, after_json=after, receipt_json=receipt))
            db.flush()
    except IntegrityError:
        previous = db.query(Event).filter_by(request_id=str(req.request_id)).one_or_none()
        if previous:
            return _replay(previous, rid, user, digest)
        raise LogisticsConflict("物流资料或操作凭据已被其他操作使用，请重新核对")
    return receipt


def request_status(db, rid, request_id, user):
    exc, _, _ = handoffs.lock_resolution(db, rid)
    event = db.query(Event).filter_by(request_id=str(request_id), resolution_id=rid).one_or_none()
    if event is not None and event.actor_id == user.id:
        return {"found": True, "receipt": _replay(event, rid, user)}
    if not _can_write(exc, user):
        raise PermissionError("无权核对此次操作回执")
    return {"found": True, "receipt": {**event.receipt_json, "existing": True}} if event else {"found": False}
