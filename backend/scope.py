"""数据范围权限工具(initiator 维度)。

把"当前用户能在 BI 里看到哪些 initiator 姓名"这件事统一在这里计算,
后续每个 BI 模块只调用 `get_initiator_scope(user, db)` 即可。

匹配规则:
- admin → 无限制(返回 None)
- 部门组长(出现在某个部门的 head_user_ids 里):
    可见 = 该部门的 visible_dept_ids 列表 (空 → 仅本部门)
    返回这些部门下所有用户的 full_name + alias 列表
- 普通员工 → 仅自己的 full_name + alias
"""
from typing import List, Optional, Set, Dict
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth.models import User, Department, UserAlias
from auth.utils import is_admin


def _names_with_aliases(user_ids: List[int], db: Session) -> List[str]:
    """收集这些 user_id 的 full_name + 全部 alias,去重返回。"""
    if not user_ids:
        return []
    names: Set[str] = set()
    users = db.query(User).filter(User.id.in_(user_ids)).all()
    for u in users:
        if u.full_name:
            names.add(u.full_name.strip())
    aliases = db.query(UserAlias).filter(UserAlias.user_id.in_(user_ids)).all()
    for a in aliases:
        if a.alias:
            names.add(a.alias.strip())
    return [n for n in names if n]


def _get_user_head_dept_ids(user: User, db: Session) -> List[int]:
    """返回 user.id 出现在 head_user_ids 中的全部部门 id。"""
    rows = db.query(Department).all()
    head_dept_ids: List[int] = []
    for d in rows:
        if d.head_user_ids and isinstance(d.head_user_ids, list):
            if user.id in d.head_user_ids:
                head_dept_ids.append(d.id)
    return head_dept_ids


def _resolve_target_user_ids(user: User, db: Session) -> List[int]:
    """计算:这个用户在 BI 能看到的 user_id 集合。

    - 部门组长:把所有"自己是 head"的部门的 visible_dept_ids 合并(空 → 本部门),
      取并集下的所有 user_id
    - 普通员工:仅自己
    """
    head_dept_ids = _get_user_head_dept_ids(user, db)
    if head_dept_ids:
        
        visible_dept_set: Set[int] = set()
        head_depts = db.query(Department).filter(Department.id.in_(head_dept_ids)).all()
        for d in head_depts:
            if d.visible_dept_ids and isinstance(d.visible_dept_ids, list) and len(d.visible_dept_ids) > 0:
                for did in d.visible_dept_ids:
                    visible_dept_set.add(int(did))
            else:
                visible_dept_set.add(d.id)
        if not visible_dept_set:
            return [user.id]
        
        users = db.query(User).filter(
            User.departments.any(Department.id.in_(visible_dept_set))
        ).all()
        ids = {u.id for u in users}
        ids.add(user.id)  
        return list(ids)
    
    return [user.id]


def get_initiator_scope(user: User, db: Session) -> Optional[List[str]]:
    """主接口。返回 None 表示无限制(admin),否则返回可见的 initiator 姓名列表。"""
    if is_admin(user):
        return None
    target_ids = _resolve_target_user_ids(user, db)
    return _names_with_aliases(target_ids, db)




def get_scope_options(user: User, db: Session) -> List[dict]:
    """返回 [{id, name, type:'dept', children:[{id, name, type:'user'}]}, ...]
    - admin → 全部部门 + 用户
    - 组长 → 仅可见部门 + 用户
    - 普通员工 → []
    """
    if is_admin(user):
        depts = db.query(Department).order_by(Department.id).all()
        dept_ids = [d.id for d in depts]
    else:
        head_dept_ids = _get_user_head_dept_ids(user, db)
        if not head_dept_ids:
            return []
        visible_dept_set: Set[int] = set()
        head_depts = db.query(Department).filter(Department.id.in_(head_dept_ids)).all()
        for d in head_depts:
            if d.visible_dept_ids and isinstance(d.visible_dept_ids, list) and len(d.visible_dept_ids) > 0:
                for did in d.visible_dept_ids:
                    visible_dept_set.add(int(did))
            else:
                visible_dept_set.add(d.id)
        dept_ids = list(visible_dept_set)
        depts = db.query(Department).filter(Department.id.in_(dept_ids)).order_by(Department.id).all()

    if not depts:
        return []

    
    users = db.query(User).filter(
        User.departments.any(Department.id.in_(dept_ids))
    ).order_by(User.id).all()
    by_dept: Dict[int, List[dict]] = {}
    dept_id_set = set(dept_ids)
    for u in users:
        
        for d in (u.departments or []):
            if d.id in dept_id_set:
                by_dept.setdefault(d.id, []).append({
                    "id": u.id,
                    "name": u.full_name or u.username,
                    "type": "user",
                })

    out: List[dict] = []
    for d in depts:
        out.append({
            "id": d.id,
            "name": d.name,
            "type": "dept",
            "children": by_dept.get(d.id, []),
        })
    return out


def collect_user_ids_from_dept_user_mix(
    dept_ids: List[int], user_ids: List[int], allowed_user_ids: Set[int], db: Session
) -> Set[int]:
    """前端可能传部门 id + 用户 id 混合(整组 / 单人)。
    把它们展开成 user_id 集合,并 ∩ allowed_user_ids(基础范围)做越权防御。
    """
    target: Set[int] = set()
    if user_ids:
        target.update(user_ids)
    if dept_ids:
        
        users = db.query(User).filter(
            User.departments.any(Department.id.in_(dept_ids))
        ).all()
        target.update(u.id for u in users)
    return target & allowed_user_ids if allowed_user_ids else target
