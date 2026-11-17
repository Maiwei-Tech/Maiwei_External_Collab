"""Monitoring is independent of the store's operating stage and its historic ACL."""
from sqlalchemy import func, select

from .models import LifecycleEvent, StoreProfile

REMOVED = "MONITOR_REMOVED"
RESTORED = "MONITOR_RESTORED"


def monitored_filter():
    
    
    last = select(
        LifecycleEvent.profile_id, LifecycleEvent.type,
        func.row_number().over(
            partition_by=LifecycleEvent.profile_id,
            order_by=(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc()),
        ).label("position"),
    ).where(LifecycleEvent.type.in_((REMOVED, RESTORED)), LifecycleEvent.profile_id.is_not(None)).subquery()
    removed = select(last.c.profile_id).where(last.c.position == 1, last.c.type == REMOVED)
    return StoreProfile.id.not_in(removed)


def is_monitored(db, profile_id):
    latest = (db.query(LifecycleEvent.type)
              .filter(LifecycleEvent.profile_id == profile_id, LifecycleEvent.type.in_((REMOVED, RESTORED)))
              .order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc()).limit(1).scalar())
    return latest != REMOVED
