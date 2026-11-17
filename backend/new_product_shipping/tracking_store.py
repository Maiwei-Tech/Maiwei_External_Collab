"""Portal-only shipment reference ledger, with ownership and optimistic writes."""
from datetime import date, datetime
from hashlib import sha256
import json
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import inspect, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from .tracking_evidence import SHANGHAI
from .tracking_models import CREATION_RECORD_SID, ShippingTrackBatch as Batch, ShippingTrackLink as Link


_CANCELED = {"CANCELED", "CANCELLED", "REJECTED", "DELETED"}


def _now():
    return datetime.now(SHANGHAI).replace(tzinfo=None)


def _iso(value):
    return value.isoformat() if value is not None else None


def _positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def ready(db):
    schema = inspect(db.get_bind())
    return all(schema.has_table(model.__tablename__) for model in (Batch, Link))


def _require_ready(db):
    if not ready(db):
        raise HTTPException(503, "发货跟踪台账尚未随发版建立数据表")


def get_batch(db, user_id, batch_id):
    _require_ready(db)
    batch = db.query(Batch).filter(Batch.id == batch_id, Batch.owner_id == user_id,
                                  Batch.sid != CREATION_RECORD_SID).first()
    if batch is None:
        raise HTTPException(404, "发货批次不存在或不在你的可见范围内")
    return batch


def _owner(batch, user_id):
    if batch.owner_id != user_id or batch.sid == CREATION_RECORD_SID:
        raise HTTPException(404, "发货批次不存在或不在你的可见范围内")


def _evidence_map(evidence):
    if evidence is None or (isinstance(evidence, dict) and evidence.get("available") is False):
        return {}
    if isinstance(evidence, dict):
        if "items" in evidence:
            evidence = evidence["items"]
        elif "source_line_id" in evidence:
            evidence = [evidence]
        else:
            evidence = list(evidence.values())
    return {str(item["source_line_id"]): item for item in evidence if isinstance(item, dict) and item.get("source_line_id")}


def _linked_quantities(links, evidence, shop):
    quantities = {}
    for link in links:
        fresh = evidence.get(link.source_line_id)
        if (fresh and fresh.get("shop") == shop and fresh.get("sku") == link.sku
                and fresh.get("serial_number") == link.serial_number
                and str(fresh.get("approval_status") or "").upper() in _CANCELED):
            continue
        for allocation in link.allocations:
            key = allocation["key"]
            quantities[key] = quantities.get(key, 0) + allocation["quantity"]
    return quantities


def _link_snapshot(link):
    snapshot = {column.name: getattr(link, column.name) for column in Link.__table__.columns}
    return {key: _iso(value) if isinstance(value, (date, datetime)) else value for key, value in snapshot.items()}


def serialize_batch(db, batch, evidence=None):
    links = db.query(Link).filter(Link.batch_id == batch.id).order_by(Link.id).all()
    fresh = _evidence_map(evidence)
    linked = _linked_quantities(links, fresh, batch.shop)
    serialized_links = []
    for link in links:
        item = _link_snapshot(link)
        item.update(manual_source="operator_registration", evidence=fresh.get(link.source_line_id))
        serialized_links.append(item)
    return {field: getattr(batch, field) for field in ("id", "name", "operator", "sid", "shop", "version", "audit")} | {
        "plan_date": _iso(batch.plan_date), "created_at": _iso(batch.created_at), "updated_at": _iso(batch.updated_at),
        "items": [dict(item, planned_quantity=linked.get(item["key"], 0),
                       remaining_quantity=max(item["quantity"] - linked.get(item["key"], 0), 0)) for item in batch.items],
        "links": serialized_links,
    }


def list_batches(db, user_id, sid):
    _require_ready(db)
    batches = db.query(Batch).filter(Batch.owner_id == user_id, Batch.sid == str(sid),
                                   Batch.sid != CREATION_RECORD_SID).order_by(Batch.id.desc()).limit(100).all()
    return [serialize_batch(db, batch) for batch in batches]


def replay_batch(db, user_id, request_key, request_hash):
    _require_ready(db)
    existing = db.query(Batch).filter(Batch.request_key == str(request_key)).first()
    if existing is not None:
        _owner(existing, user_id)
        if existing.request_hash != request_hash:
            raise HTTPException(409, "保存请求已使用且内容不同，请重新创建批次")
    return existing


def create_batch(db, user_id, payload):
    _require_ready(db)
    try:
        request_key = str(UUID(str(payload["request_key"])))
        plan_date = date.fromisoformat(str(payload["plan_date"]))
        canonical = json.dumps(dict(payload, request_key=request_key, plan_date=plan_date.isoformat()),
                               sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(422, "批次日期或保存请求编号无效") from None
    items = payload.get("items") or []
    keys = [item.get("key") for item in items if isinstance(item, dict)]
    if (not items or len(items) > 2000 or len(keys) != len(items) or len(set(keys)) != len(items)
            or any(not item.get("key") or not item.get("sku") or not _positive(item.get("quantity")) for item in items)):
        raise HTTPException(422, "批次产品来源键或数量无效")
    if any(not str(payload.get(field) or "").strip() for field in ("name", "operator", "sid", "shop")):
        raise HTTPException(422, "批次名称、运营和目标店铺不能为空")
    fingerprint = payload.get("request_hash") or sha256(canonical.encode()).hexdigest()
    if not isinstance(fingerprint, str) or len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint):
        raise HTTPException(422, "保存请求指纹无效")

    def replay():
        existing = replay_batch(db, user_id, request_key, fingerprint)
        if existing is not None:
            return serialize_batch(db, existing)
        return None

    previous = replay()
    if previous is not None:
        return previous
    now = _now()
    batch = Batch(name=payload["name"], owner_id=user_id, operator=payload["operator"], sid=str(payload["sid"]),
                  shop=payload["shop"], plan_date=plan_date, request_key=request_key, request_hash=fingerprint,
                  items=json.loads(canonical)["items"], created_at=now, updated_at=now, version=1,
                  audit=[{"actor_id": user_id, "at": now.isoformat(), "version": 1,
                          "action": "created", "source": "operator_ledger"}])
    try:
        
        
        values = {column.name: getattr(batch, column.name) for column in Batch.__table__.columns
                  if column.name not in {"id", "creation_record", "draft_file"}}
        result = db.execute(Batch.__table__.insert().values(**values))
        batch_id = result.inserted_primary_key[0]
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = replay()
        if previous is not None:
            return previous
        raise HTTPException(409, "批次已被同时保存，请刷新后重试") from None
    return serialize_batch(db, get_batch(db, user_id, batch_id))


def _claim_batch(db, batch, version, actor, event):
    _owner(batch, actor)
    if not _positive(version):
        raise HTTPException(422, "请提供当前批次版本")
    if batch.version != version:
        raise HTTPException(409, "批次已更新，请刷新后重试")
    now = _now()
    audit = list(batch.audit or []) + [{"actor_id": actor, "at": now.isoformat(), "version": version + 1, **event}]
    claimed = db.execute(update(Batch).where(Batch.id == batch.id, Batch.owner_id == actor, Batch.version == version)
                         .values(version=Batch.version + 1, updated_at=now, audit=audit),
                         execution_options={"synchronize_session": False})
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "批次已更新，请刷新后重试")
    db.refresh(batch)


def link_plan(db, batch, payload, evidence, *, user_id):
    _owner(batch, user_id)
    fresh = _evidence_map(evidence)
    source_id = str(payload.get("source_line_id") or "")
    row = fresh.get(source_id)
    if (row is None or row.get("shop") != batch.shop or not row.get("serial_number") or not row.get("sku")
            or str(row.get("approval_status") or "").upper() in _CANCELED or not _positive(row.get("plan_qty"))):
        raise HTTPException(422, "未取得当前店铺有效正式计划及计划数量，请刷新核对")
    if any(field in payload and payload[field] != row[field] for field in ("serial_number", "sku", "plan_qty")):
        raise HTTPException(422, "正式计划身份或数量已变化，请刷新核对")
    allocations = payload.get("allocations") or []
    items = {item["key"]: item for item in batch.items}
    keys = [allocation.get("key") for allocation in allocations if isinstance(allocation, dict)]
    if not allocations or len(keys) != len(allocations) or len(set(keys)) != len(keys):
        raise HTTPException(422, "请选择唯一批次来源行并填写关联数量")
    links = db.query(Link).filter(Link.batch_id == batch.id).all()
    linked = _linked_quantities(links, fresh, batch.shop)
    for allocation in allocations:
        item = items.get(allocation.get("key"))
        quantity = allocation.get("quantity")
        if item is None or item["sku"] != row["sku"] or not _positive(quantity):
            raise HTTPException(422, "关联来源、SKU或数量不匹配")
        if any(item.get(field) and row.get("source_" + field) and item[field] != row["source_" + field]
               for field in ("msku", "fnsku")):
            raise HTTPException(422, "正式计划链接身份与批次来源不匹配")
        if linked.get(item["key"], 0) + quantity > item["quantity"]:
            raise HTTPException(422, "累计关联数量超过批次来源数量")
    if sum(allocation["quantity"] for allocation in allocations) > row["plan_qty"]:
        raise HTTPException(422, "关联数量超过当前正式计划数量")
    now = _now()
    try:
        _claim_batch(db, batch, payload.get("version"), user_id, {"action": "linked", "source_line_id": source_id})
        db.add(Link(batch_id=batch.id, source_line_id=source_id, serial_number=row["serial_number"], sku=row["sku"],
                    plan_qty=row["plan_qty"], allocations=allocations, note="", created_at=now, updated_at=now, version=1,
                    events=[{"actor_id": user_id, "at": now.isoformat(), "version": 1,
                             "action": "linked", "source": "operator_registration"}]))
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "正式计划已关联或批次已更新，请刷新核对") from None
    return batch


def _registered_date(value):
    if value is None or value == "":
        return None
    try:
        parsed = date.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(422, "登记日期无效") from None
    if parsed > _now().date():
        raise HTTPException(422, "实际交运及到货日期不能晚于今天")
    return parsed


def update_link(db, batch, link_id, payload, *, user_id):
    _owner(batch, user_id)
    link = db.query(Link).filter(Link.id == link_id, Link.batch_id == batch.id).first()
    if link is None:
        raise HTTPException(404, "关联记录不存在")
    if not _positive(payload.get("version")) or link.version != payload["version"]:
        raise HTTPException(409, "关联记录已更新，请刷新后重试")
    dispatch = _registered_date(payload.get("dispatch_date", link.dispatch_date))
    arrived = _registered_date(payload.get("arrived_date", link.arrived_date))
    if dispatch and arrived and arrived < dispatch:
        raise HTTPException(422, "实际到货日期不能早于交运日期")
    eta_days = payload.get("eta_days", link.eta_days)
    if eta_days is not None and (not _positive(eta_days) or eta_days > 365):
        raise HTTPException(422, "预计运输天数须为1–365天")
    note = payload.get("note", link.note)
    if not isinstance(note, str) or len(note) > 1000:
        raise HTTPException(422, "备注最多1000字")
    now = _now()
    change = {"dispatch_date": _iso(dispatch), "arrived_date": _iso(arrived), "eta_days": eta_days, "note": note}
    try:
        _claim_batch(db, batch, batch.version, user_id, {"action": "dates_updated", "link_id": link.id})
        siblings = db.query(Link).filter(Link.batch_id == batch.id, Link.serial_number == link.serial_number).with_for_update().all()
        for sibling in siblings:
            sibling.dispatch_date, sibling.arrived_date, sibling.eta_days, sibling.note = dispatch, arrived, eta_days, note
            sibling.updated_at = now
            sibling.events = list(sibling.events or []) + [{"actor_id": user_id, "at": now.isoformat(), "version": sibling.version + 1,
                "action": "dates_updated", "source": "operator_registration", **change}]
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "关联记录或批次已更新，请刷新后重试") from None
    return batch


def unlink_plan(db, batch, link_id, payload, *, user_id):
    """Remove only a Portal association; keep its complete history in audit."""
    _owner(batch, user_id)
    link = db.query(Link).filter(Link.id == link_id, Link.batch_id == batch.id).first()
    if link is None:
        raise HTTPException(404, "关联记录不存在")
    if not _positive(payload.get("version")) or link.version != payload["version"]:
        raise HTTPException(409, "关联记录已更新，请刷新后重试")
    before = _link_snapshot(link)
    try:
        _claim_batch(db, batch, batch.version, user_id, {"action": "unlinked", "source": "operator_registration", "before": before})
        db.delete(link)  
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "关联记录或批次已更新，请刷新后重试") from None
    return batch
