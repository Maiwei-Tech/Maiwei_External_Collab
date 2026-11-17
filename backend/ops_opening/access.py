from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from fastapi import HTTPException
from auth.models import User, Department
from auth.utils import is_admin
from scope import _resolve_target_user_ids
from ops_opening.models import OpeningActiveDay

PUHUO_GROUPS = frozenset({"演示业务组01", "演示业务组02", "演示业务组04", "演示业务组03", "演示业务组05"})


EXISTING_WEEK_ASSIGNEES = {
    date(2026, 9, 14): frozenset({148}),
    date(2026, 9, 21): frozenset({148}),
    date(2026, 9, 28): frozenset({125, 148}),
}


LEARNING_ASSIGNEES_START = date(2026, 10, 12)
LEARNING_ASSIGNEES = {
    125: ("演示人员067",),
    148: ("演示人员042",),
    154: ("演示人员031", "演示人员052"),
    155: ("演示人员020", "彭"),
}


def current_week():
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    return today - timedelta(days=today.weekday())


@dataclass
class OpeningAccess:
    user_id: int
    user_name: str
    admin: bool
    can_manage: bool
    allowed_ids: set[int]


def get_access(user: User, db: Session) -> OpeningAccess:
    from portal.router import get_user_visible_menu_keys
    admin = is_admin(user)
    visible = set() if admin else set(get_user_visible_menu_keys(user, db))
    if not admin and "ops_opening" not in visible:
        raise HTTPException(403, "没有开品任务访问权限")
    can_manage = admin or "ops_opening_manage" in visible
    if admin:
        ids = {row[0] for row in db.query(User.id).all()}
    elif can_manage:
        ids = set(_resolve_target_user_ids(user, db))
    else:
        
        ids = {user.id}
    return OpeningAccess(user.id, user.full_name, admin, can_manage, ids)


def _puhuo_departments(db):
    departments = db.query(Department).all()
    parents = {d.id for d in departments if d.name == "亚马逊铺货项目部" and d.parent_id is None}
    groups = {d.id: d.name for d in departments if d.parent_id in parents and d.name in PUHUO_GROUPS}
    while True:
        children = {d.id: groups[d.parent_id] for d in departments if d.parent_id in groups and d.id not in groups}
        if not children:
            break
        groups.update(children)
    heads = {uid for d in departments if d.id in groups or d.id in parents for uid in (d.head_user_ids or [])}
    return groups, heads


def _roster_criteria(db, week_start):
    effective_week = week_start if week_start is not None else current_week()
    groups, heads = _puhuo_departments(db)
    eligible = User.departments.any(Department.id.in_(groups)) & User.id.notin_(heads)
    confirmed_names = {}
    if effective_week >= LEARNING_ASSIGNEES_START:
        learning = db.query(Department).filter(
            Department.name == "学习小组",
            Department.parent.has(name="亚马逊铺货项目部", parent_id=None)).all()
        learning_heads = heads | {uid for d in learning for uid in (d.head_user_ids or [])}
        identities = or_(*((User.id == uid) & User.full_name.in_(names)
                           for uid, names in LEARNING_ASSIGNEES.items()))
        eligible = or_(eligible, identities
                       & User.departments.any(Department.id.in_([d.id for d in learning]))) & User.id.notin_(learning_heads)
        confirmed_names = LEARNING_ASSIGNEES
    if week_start in EXISTING_WEEK_ASSIGNEES:
        existing = select(OpeningActiveDay.employee_id).where(
            OpeningActiveDay.employee_id.in_(EXISTING_WEEK_ASSIGNEES[week_start]),
            OpeningActiveDay.work_date >= week_start, OpeningActiveDay.work_date <= week_start + timedelta(days=6))
        eligible = or_(eligible, User.id.in_(existing))
    return groups, confirmed_names, eligible


def can_view_artwork_capacity(db, access, scope, week_start):
    if scope != "team" or not access.can_manage:
        return False
    if access.admin:
        return True
    
    
    _, _, eligible = _roster_criteria(db, week_start)
    outside = db.query(User.id).filter(User.is_active.is_(True), eligible, User.id.notin_(access.allowed_ids))
    return bool(access.allowed_ids) and outside.first() is None


def roster(db: Session, access: OpeningAccess, *, week_start=None):
    
    groups, confirmed_names, eligible = _roster_criteria(db, week_start)
    query = db.query(User).filter(User.id.in_(access.allowed_ids), User.is_active.is_(True), eligible)
    people = []
    for u in query.order_by(User.full_name, User.id).all():
        names = confirmed_names.get(u.id, ())
        names = names if u.full_name in names else (u.full_name,)
        people.append({"id": u.id, "name": names[0], "name_aliases": list(names[1:]), "active": u.is_active,
                       "team_name": " / ".join(sorted({groups[d.id] for d in u.departments if d.id in groups}
                                                       or {d.name for d in u.departments}))})
    return people
