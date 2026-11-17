"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import get_db
from auth.dependencies import get_current_active_user
from auth.models import User
from auth.utils import is_admin
from listing.db import get_db_engine
from listing.services.op_log import (
    EVENT_LABELS, MODULE_PREFIXES, EventType, actor_of, log_event, module_of,
)

router = APIRouter(prefix="/api/op-log", tags=["operation-log"])


def _can_view_all(user: User, db: Session) -> bool:
    """能否看「全部人」的操作日志:admin 或被授权 op_log 菜单的主管 → True;
    普通员工 → False(只能看自己)。"""
    if is_admin(user):
        return True
    try:
        
        
        from portal.permission_runtime import capability_allowed
        from portal.router import get_user_visible_menu_keys
        return capability_allowed(
            user, "op_log.full_view", get_user_visible_menu_keys(user, db)
        )
    except Exception:  # noqa: BLE001
        return False


class TrackIn(BaseModel):
    module: Optional[str] = None       
    action: str                        
    target: Optional[str] = None       
    sku: Optional[str] = None
    group_id: Optional[int] = None
    detail: Optional[Any] = None       


@router.post("/track")
def track_click(payload: TrackIn, current_user: User = Depends(get_current_active_user)):
    """前端点击埋点。fire-and-forget:任何异常都不影响调用方,恒返回 {ok:True}。"""
    action = (payload.action or "").strip()
    if not action:
        return {"ok": False, "reason": "empty action"}
    module = (payload.module or "").strip().lower()
    event_type = EventType.ARTWORK_CLICK if module == "artwork" else EventType.OPS_CLICK
    name, uid = actor_of(current_user)
    log_event(
        get_db_engine(),
        event_type=event_type,
        actor=name, actor_uid=uid,
        sku=(payload.sku or None), group_id=payload.group_id,
        title=action,
        detail={"module": (module or "ops"), "action": action,
                "target": payload.target, "extra": payload.detail},
    )
    return {"ok": True}


def _parse_detail(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:  # noqa: BLE001
        return v


def _date_to_filter(value: str) -> tuple[str, str]:
    """Treat a date-only upper bound as the end of that calendar day."""
    raw = value.strip()
    if len(raw) == 10:
        try:
            next_day = date.fromisoformat(raw) + timedelta(days=1)
            return "occurred_at < :dto", next_day.isoformat()
        except ValueError:
            pass
    return "occurred_at <= :dto", raw


@router.get("/records")
def list_records(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    module: Optional[str] = Query(None, description="artwork | ops"),
    event_type: Optional[str] = Query(None),
    actor: Optional[str] = Query(None),
    actor_uid: Optional[str] = Query(None),
    sku: Optional[str] = Query(None),
    group_id: Optional[int] = Query(None),
    date_from: Optional[str] = Query(None, description="YYYY-MM-DD[ HH:MM:SS]"),
    date_to: Optional[str] = Query(None),
    real_only: bool = Query(False, description="仅真人操作(actor_uid 非空)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    """管理员/授权主管看全部;普通员工只看自己的(服务端强制,前端改不了)。"""
    can_all = _can_view_all(current_user, db)
    where = []
    params: dict = {}

    if module in MODULE_PREFIXES:
        ors = []
        for i, p in enumerate(MODULE_PREFIXES[module]):
            ors.append(f"event_type LIKE :mp{i}")
            params[f"mp{i}"] = p + "%"
        where.append("(" + " OR ".join(ors) + ")")

    if can_all:
        
        if actor:
            where.append("actor LIKE :actor"); params["actor"] = f"%{actor}%"
        if actor_uid:
            where.append("actor_uid = :auid"); params["auid"] = str(actor_uid)
        if real_only:
            where.append("actor_uid IS NOT NULL")
    else:
        
        
        self_name = (current_user.full_name or current_user.username or "").strip()
        where.append("(actor_uid = :selfuid OR (actor_uid IS NULL AND actor = :selfname))")
        params["selfuid"] = str(current_user.id)
        params["selfname"] = self_name

    if event_type:
        where.append("event_type = :etype"); params["etype"] = event_type
    if sku:
        where.append("sku LIKE :sku"); params["sku"] = f"%{sku}%"
    if group_id is not None:
        where.append("group_id = :gid"); params["gid"] = group_id
    if date_from:
        where.append("occurred_at >= :dfrom"); params["dfrom"] = date_from
    elif not sku and group_id is None:
        
        where.append("occurred_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)")
    if date_to:
        clause, upper_bound = _date_to_filter(date_to)
        where.append(clause); params["dto"] = upper_bound

    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    params["limit"] = page_size
    params["offset"] = (page - 1) * page_size

    eng = get_db_engine()
    with eng.connect() as c:
        total = c.execute(text(f"SELECT COUNT(*) FROM listing_product_events{wsql}"), params).scalar() or 0
        rows = c.execute(text(
            f"""
            SELECT id, sku, group_id, event_type, actor, actor_uid,
                   event_title, event_detail, occurred_at
            FROM listing_product_events{wsql}
            ORDER BY occurred_at DESC, id DESC
            LIMIT :limit OFFSET :offset
            """), params).mappings().all()

    items = []
    for r in rows:
        et = r["event_type"]
        items.append({
            "id": r["id"],
            "sku": r["sku"] or None,
            "groupId": r["group_id"],
            "eventType": et,
            "eventLabel": EVENT_LABELS.get(et, et),
            "module": module_of(et),
            "actor": r["actor"],
            "actorUid": r["actor_uid"],
            "title": r["event_title"],
            "detail": _parse_detail(r["event_detail"]),
            "occurredAt": str(r["occurred_at"]) if r["occurred_at"] else None,
        })
    return {"total": total, "page": page, "pageSize": page_size,
            "items": items, "canViewAll": can_all}


@router.get("/filters")
def filters(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """下拉选项:动作枚举(带标签)+ 操作人列表。
    canViewAll=True(admin/授权主管)才返回操作人列表(近 30 天真人,有界查询);
    普通员工只能看自己,不给操作人下拉。"""
    can_all = _can_view_all(current_user, db)
    actors = []
    if can_all:
        eng = get_db_engine()
        try:
            with eng.connect() as c:
                rows = c.execute(text(
                    """
                    SELECT actor_uid, MAX(actor) AS actor, COUNT(*) AS n
                    FROM listing_product_events
                    WHERE actor_uid IS NOT NULL
                      AND occurred_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
                    GROUP BY actor_uid
                    ORDER BY n DESC
                    LIMIT 200
                    """)).mappings().all()
                actors = [{"actorUid": r["actor_uid"], "actor": r["actor"], "count": r["n"]} for r in rows]
        except Exception as e:  # noqa: BLE001
            print(f"[op_log] filters actors query failed: {e}")
    event_types = [{"value": k, "label": v} for k, v in EVENT_LABELS.items()]
    modules = [{"value": "ops", "label": "运营台"}, {"value": "artwork", "label": "美工工作台"}]
    return {"eventTypes": event_types, "actors": actors, "modules": modules,
            "canViewAll": can_all}
