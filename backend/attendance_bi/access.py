"""Attendance is personal data: only explicit grants or headed teams widen scope."""
from dataclasses import dataclass

from sqlalchemy.orm import Session, selectinload

from auth.models import Department, User, user_departments
from attendance_bi.models import AttendanceViewerGrant



EXCLUDED_DEPARTMENT_NAMES = frozenset({"演示业务组06"})


@dataclass
class AttendanceScope:
    kind: str
    label: str
    users: list[User]
    departments: list[Department]


def resolve_scope(db: Session, user: User) -> AttendanceScope:
    departments = db.query(Department).order_by(Department.id).all()
    excluded_ids = {d.id for d in departments if d.name in EXCLUDED_DEPARTMENT_NAMES}
    while True:
        children = {d.id for d in departments if d.parent_id in excluded_ids}
        if children <= excluded_ids:
            break
        excluded_ids.update(children)
    departments = [d for d in departments if d.id not in excluded_ids]
    query = db.query(User).options(selectinload(User.departments)).filter(User.is_active.is_(True))
    if excluded_ids:
        
        query = query.filter(~User.departments.any(Department.id.in_(excluded_ids)))
    if db.get(AttendanceViewerGrant, user.id) is not None:
        return AttendanceScope("all", "全公司（不含仓库）· 已授权", query.order_by(User.id).all(), departments)

    
    
    headed = {
        d.id for d in departments
        if isinstance(d.head_user_ids, list) and user.id in d.head_user_ids
    }
    if headed:
        team_ids = set(headed)
        while True:
            children = {d.id for d in departments if d.parent_id in team_ids}
            if children <= team_ids:
                break
            team_ids.update(children)
        member_ids = {uid for (uid,) in db.query(user_departments.c.user_id).filter(
            user_departments.c.department_id.in_(team_ids)
        ).all()} | {user.id}
        return AttendanceScope(
            "team", "负责的小组及本人",
            query.filter(User.id.in_(member_ids)).order_by(User.id).all(),
            [d for d in departments if d.id in team_ids],
        )
    members = query.filter(User.id == user.id).all()
    own_ids = {d.id for member in members for d in member.departments}
    return AttendanceScope("self", "仅查看本人", members, [d for d in departments if d.id in own_ids])
