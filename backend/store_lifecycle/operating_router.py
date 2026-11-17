"""Read-only operating routes. Every request rechecks store and field access."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from database import get_db
from portal.menu_access import require_menu
from .acl import get_profile, has_capability
from . import operating

router = APIRouter(tags=["店铺经营周期"])
menu_access = require_menu("store_lifecycle")


@router.get("/shops/{profile_id}/operating-series")
def series(profile_id: str, first: date | None = Query(None, alias="from"),
           last: date | None = Query(None, alias="to"),
           granularity: Literal["day", "week"] = "day", ad_scope: Literal["SP_PRODUCT", "SB_CAMPAIGN", "SD_CAMPAIGN"] = "SP_PRODUCT",
           range_days: int = Query(30),
           db: Session = Depends(get_db), user=Depends(menu_access)):
    profile = get_profile(db, user, profile_id)
    if range_days not in {30, 90}:
        raise HTTPException(422, "快捷范围仅支持30或90天")
    return operating.load_series(db, profile, first, last, range_days=range_days,
                                 granularity=granularity, ad_scope=ad_scope, allow_ads=has_capability(user, "ads"))


@router.get("/shops/{profile_id}/operating-events")
def events(profile_id: str, first: date | None = Query(None, alias="from"),
           last: date | None = Query(None, alias="to"), kind: str | None = Query(None, alias="type"),
           cursor: str | None = Query(None, max_length=1500), size: int = Query(20, ge=1, le=100),
           db: Session = Depends(get_db), user=Depends(menu_access)):
    profile = get_profile(db, user, profile_id)
    return operating.list_events(db, profile, first, last, kind=kind, cursor=cursor, size=size,
                                 allow_ads=has_capability(user, "ads"))


@router.get("/shops/{profile_id}/operating-events/{event_id}")
def event_detail(profile_id: str, event_id: str, db: Session = Depends(get_db), user=Depends(menu_access)):
    from .models import LifecycleEvent
    profile = get_profile(db, user, profile_id)
    allow_ads = has_capability(user, "ads")
    event = operating.load_event(db, profile, event_id, allow_ads)
    result = operating.event_dto(event, operating.site_zone(profile))
    
    corrections, current, seen = [], event, {event.id}
    for _ in range(100):
        if not current.corrects_id or current.corrects_id in seen:
            break
        previous = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id,
                                                   LifecycleEvent.id == current.corrects_id).first()
        if previous is None or (not allow_ads and previous.type == "AD_CHANGED"):
            break
        seen.add(previous.id)
        corrections.append(operating.event_dto(previous, operating.site_zone(profile)))
        current = previous
    result["corrections"] = corrections
    return result


@router.get("/shops/{profile_id}/event-comparison")
def comparison(profile_id: str, event_id: str, window_days: int = Query(7),
               ad_scope: Literal["SP_PRODUCT", "SB_CAMPAIGN", "SD_CAMPAIGN"] = "SP_PRODUCT",
               db: Session = Depends(get_db), user=Depends(menu_access)):
    profile = get_profile(db, user, profile_id)
    return operating.load_comparison(db, profile, event_id, window_days,
                                     ad_scope=ad_scope, allow_ads=has_capability(user, "ads"))
