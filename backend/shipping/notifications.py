from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session, selectinload

from auth.models import User
from shipping.models import ShippingNode, ShippingOrder
from shipping.schemas import ShippingNotification


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _name_map(db: Session, uids) -> Dict[int, str]:
    ids = {u for u in uids if u}
    if not ids:
        return {}
    rows = db.query(User.id, User.full_name, User.username).filter(User.id.in_(ids)).all()
    return {r[0]: (r[1] or r[2] or f"#{r[0]}") for r in rows}


def _pending_shipping_notifications_for_user(
    orders: List[ShippingOrder],
    user: User,
    names: Dict[int, str],
) -> List[ShippingNotification]:
    out: List[ShippingNotification] = []
    for o in orders:
        cur = next((n for n in (getattr(o, "nodes", None) or []) if n.id == o.current_node_id), None)
        if not cur or cur.result != "待处理":
            continue
        if user.id not in (cur.candidate_uids or []):
            continue
        description = " ".join(
            part for part in [getattr(o, "store", None), getattr(o, "country", None)] if part
        )
        item: Dict[str, Any] = {
            "id": o.id,
            "type": "shipping-approval",
            "title": getattr(o, "title", None) or "发货审批",
            "code": getattr(o, "code", None) or "",
            "currentNode": cur.node_name or "",
            "creator": names.get(o.creator_uid, ""),
            "createdAt": _iso(getattr(o, "created_at", None)),
            "status": getattr(o, "status", None) or "",
            "description": description,
        }
        out.append(ShippingNotification(**item))
    return out


def build_shipping_notifications(db: Session, user: User) -> List[ShippingNotification]:
    pend = db.query(ShippingNode.order_id, ShippingNode.candidate_uids).filter(
        ShippingNode.result == "待处理"
    ).all()
    ids = [oid for (oid, cands) in pend if user.id in (cands or [])]
    if not ids:
        return []
    rows = (
        db.query(ShippingOrder)
        .options(selectinload(ShippingOrder.nodes))
        .filter(ShippingOrder.id.in_(ids))
        .order_by(ShippingOrder.updated_at.desc(), ShippingOrder.id.desc())
        .limit(30)
        .all()
    )
    names = _name_map(db, [o.creator_uid for o in rows])
    return _pending_shipping_notifications_for_user(rows, user, names)
