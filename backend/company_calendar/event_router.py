"""四国运营事件：全员读，首页按店铺范围读，人事/管理员维护。"""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from company_calendar.event_schemas import COUNTRIES, EventKind, EventList, EventOut, EventUpdate, EventWrite
from company_calendar.models import CalendarEvent
from database import get_db
from portal.menu_access import require_menu
from stores.acl import get_user_visible_stores

router = APIRouter()
require_hr = require_menu("hr")
COUNTRY_ALIASES = {"GB": "UK", "英国": "UK", "澳洲": "AU", "澳大利亚": "AU", "法国": "FR", "德国": "DE"}


def my_countries(user, db):
    try:
        stores = get_user_visible_stores(user, db)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "店铺国家范围暂时无法读取，请重试") from exc
    found = set()
    for store in stores:
        if store.status != "active" or (store.platform or "").strip().casefold() not in {"amazon", "亚马逊"}:
            continue
        region = (store.region or "").strip().upper()
        country = COUNTRY_ALIASES.get(region, region)
        if country in COUNTRIES:
            found.add(country)
    return [country for country in COUNTRIES if country in found]


def can_manage(user, db):
    if is_admin(user):
        return True
    from portal.router import get_user_visible_menu_keys
    return "hr" in get_user_visible_menu_keys(user, db)


@router.get("/events", response_model=EventList)
def list_events(
    start: date,
    end: date,
    countries: str = "",
    kind: EventKind | None = None,
    scope: Literal["all", "mine"] = "all",
    db: Session = Depends(get_db),
    user=Depends(get_current_active_user),
):
    if start > end or (end - start).days >= 732:
        raise HTTPException(422, "日期区间须为1至732天")
    requested = {part.strip() for part in countries.split(",") if part.strip()}
    if requested - set(COUNTRIES):
        raise HTTPException(422, "仅支持澳洲、英国、法国、德国")
    available = my_countries(user, db) if scope == "mine" else list(COUNTRIES)
    selected = [country for country in available if not requested or country in requested]
    rows = []
    if selected:
        query = db.query(CalendarEvent).filter(
            CalendarEvent.is_deleted.is_(False), CalendarEvent.country.in_(selected),
            or_(
                and_(CalendarEvent.start_date <= end, CalendarEvent.end_date >= start),
                and_(CalendarEvent.start_date.is_(None), CalendarEvent.year >= start.year, CalendarEvent.year <= end.year),
            ),
        )
        if kind:
            query = query.filter(CalendarEvent.kind == kind)
        rows = query.order_by(CalendarEvent.start_date.is_(None), CalendarEvent.start_date, CalendarEvent.country, CalendarEvent.id).all()
    return {"countries": available, "events": rows, "can_manage": can_manage(user, db)}


def actor_values(user):
    return {"updated_by": user.id, "updated_by_name": user.full_name or user.username,
            "updated_at": datetime.now()}


@router.post("/events", response_model=EventOut, status_code=201)
def create_event(payload: EventWrite, db: Session = Depends(get_db), user=Depends(require_hr)):
    row = CalendarEvent(**payload.database_values(), **actor_values(user))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/events/{event_id}", response_model=EventOut)
def update_event(event_id: int, payload: EventUpdate, db: Session = Depends(get_db), user=Depends(require_hr)):
    row = db.query(CalendarEvent).filter(CalendarEvent.id == event_id, CalendarEvent.is_deleted.is_(False)).first()
    if row is None:
        raise HTTPException(404, "事件已删除或不存在")
    values = payload.database_values()
    values["version"] = payload.version + 1
    changed = db.query(CalendarEvent).filter(
        CalendarEvent.id == event_id, CalendarEvent.version == payload.version, CalendarEvent.is_deleted.is_(False),
    ).update({**values, **actor_values(user)}, synchronize_session=False)
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "事件已被其他人修改，请刷新后再编辑")
    db.commit()
    db.refresh(row)
    return row


@router.delete("/events/{event_id}")
def delete_event(event_id: int, version: int = Query(ge=1), db: Session = Depends(get_db), user=Depends(require_hr)):
    row = db.query(CalendarEvent).filter(CalendarEvent.id == event_id, CalendarEvent.is_deleted.is_(False)).first()
    if row is None:
        raise HTTPException(404, "事件已删除或不存在")
    changed = db.query(CalendarEvent).filter(
        CalendarEvent.id == event_id, CalendarEvent.version == version, CalendarEvent.is_deleted.is_(False),
    ).update({"is_deleted": True, "version": version + 1, **actor_values(user)}, synchronize_session=False)
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "事件已被其他人修改，请刷新后再删除")
    db.commit()
    return {"deleted": 1}
