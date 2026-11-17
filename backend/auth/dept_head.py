"""部门组长(head)能力工具 — `Department.head_user_ids` 字段的业务读取层。

需求:用户被标为某部门的组长(head_user_ids 数组里含其 user_id)后,在 BI 看板里
应该看到本部门**全员**的 scope 数据(店铺合集 / 部门聚合)。

`Department.head_user_ids` 是 JSON 列(`[user_id, user_id, ...]`),部门
管理界面用 admin 后台勾选。本模块提供:
- `is_dept_head(user, dept_id, db)`     — 单部门校验
- `get_head_dept_ids(user, db)`          — 用户作为 head 的所有部门 id
- `get_dept_member_ids(dept_id, db)`     — 部门所有成员 user_id(用于 store scope 扩展)
"""
from typing import List, Optional, Set
from sqlalchemy.orm import Session

from auth.models import User, Department, user_departments


def is_dept_head(user: User, dept_id: int, db: Session) -> bool:
    """user 是否在 dept_id 部门的 head_user_ids JSON 数组里。"""
    if not user:
        return False
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept or not dept.head_user_ids:
        return False
    try:
        return user.id in dept.head_user_ids
    except TypeError:
        
        return False


def get_head_dept_ids(user: User, db: Session) -> List[int]:
    """返回用户作为 head 的所有 department id 列表。

    实现:扫所有 Department.head_user_ids JSON,看 user.id 在哪些数组里。
    中小规模(<50 部门)没性能问题。真要扩需要 MySQL JSON_CONTAINS 索引。
    """
    if not user:
        return []
    depts = db.query(Department).filter(Department.head_user_ids.isnot(None)).all()
    out: List[int] = []
    for d in depts:
        try:
            if user.id in (d.head_user_ids or []):
                out.append(d.id)
        except TypeError:
            
            continue
    return out


def get_dept_member_ids(dept_id: int, db: Session) -> Set[int]:
    """返回某部门所有成员的 user_id 集合(走 user_departments 多对多)。"""
    rows = db.query(user_departments.c.user_id).filter(
        user_departments.c.department_id == dept_id
    ).all()
    return {r[0] for r in rows}


def get_member_ids_under_user_as_head(user: User, db: Session) -> Set[int]:
    """返回"用户作为 head 能看到的所有成员 user_id 合集"(用户自己也在内)。

    用法:BI 看板 store scope 扩展时,先拿这些 user_ids,再查这些 user 的
    user_store_acl 并并入返回。
    """
    if not user:
        return set()
    head_dept_ids = get_head_dept_ids(user, db)
    if not head_dept_ids:
        return {user.id}
    members = {user.id}
    for did in head_dept_ids:
        members |= get_dept_member_ids(did, db)
    return members


def get_department_member_full_names_by_name(
    dept_name: str,
    db: Session,
    *,
    active_only: bool = True,
    exclude: Optional[Set[str]] = None,
) -> List[str]:
    """按部门名返回成员 full_name 列表(默认在职,去 exclude,按名排序)。

    多个同名部门则合并去重(正常部门名唯一)。用于「美工组看板按部门动态读名单」——
    名单不再硬编码,后台「部门管理」增删成员即时生效(新人自动进、离职自动出)。
    """
    name = (dept_name or "").strip()
    if not name:
        return []
    dept_ids = [d.id for d in db.query(Department.id).filter(Department.name == name).all()]
    if not dept_ids:
        return []
    member_ids: Set[int] = set()
    for did in dept_ids:
        member_ids |= get_dept_member_ids(did, db)
    if not member_ids:
        return []
    query = db.query(User.full_name).filter(User.id.in_(member_ids))
    if active_only:
        query = query.filter(User.is_active.is_(True))
    excl = {e.strip() for e in (exclude or set()) if e and str(e).strip()}
    names = {(r[0] or "").strip() for r in query.all()} - {""} - excl
    return sorted(names)


def get_member_full_names_under_user_as_head(user: User, db: Session) -> List[str]:
    """See the collaboration README for environment and data scope."""
    member_ids = get_member_ids_under_user_as_head(user, db)
    if not member_ids:
        return []
    rows = db.query(User.full_name).filter(User.id.in_(member_ids)).all()
    names = sorted({(r[0] or "").strip() for r in rows} - {""})
    self_name = (user.full_name or "").strip()
    if self_name:
        names = [self_name] + [n for n in names if n != self_name]
    return names
