
"""美工部在职名单与主管身份；精铺手动派单的候选人由部门归属决定。"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Set

from sqlalchemy.orm import Session

from auth.models import Department, User, user_departments
from listing.services import artwork_dashboard as ad






ARTWORK_DEPT_NAME = "美工部"
PH_ARTWORK_DEPT_NAME = "铺货美工"
JP_ARTWORK_DEPT_NAME = "精铺美工"


_CACHE_TTL_SECONDS = 60
_cache_lock = threading.Lock()
_cache: Dict[str, tuple] = {}


def _cached(key: str, producer):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL_SECONDS:
            return hit[1]
    value = producer()
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def clear_cache() -> None:
    """测试与部门改动后的手动失效入口。"""
    with _cache_lock:
        _cache.clear()


def _subtree_ids(depts, root_ids) -> Set[int]:
    """root_ids 及其全部下级部门的 id(按 parent_id 往下走,防环)。"""
    children: Dict[Optional[int], List[int]] = {}
    for dept_id, _name, parent_id in depts:
        children.setdefault(parent_id, []).append(dept_id)
    seen: Set[int] = set()
    stack = list(root_ids)
    while stack:
        dept_id = stack.pop()
        if dept_id in seen:
            continue
        seen.add(dept_id)
        stack.extend(children.get(dept_id, []))
    return seen


def _active_member_names(db: Session, dept_ids: Set[int]) -> Set[str]:
    """直接挂在这些部门里的在职员工姓名。"""
    if not dept_ids:
        return set()
    user_ids = {row[0] for row in db.query(user_departments.c.user_id).filter(
        user_departments.c.department_id.in_(dept_ids)).all()}
    if not user_ids:
        return set()
    rows = db.query(User.full_name).filter(
        User.id.in_(user_ids), User.is_active.is_(True)).all()
    return {(row[0] or "").strip() for row in rows} - {""}


def artwork_roster(db: Session) -> Dict[str, List[str]]:
    """按通讯录明确的铺货 / 精铺部门读取在职美工，各自按名排序。

    每次现查，停用/调组立即生效；查询失败直接抛，不能用空名单或历史名单顶上。
    """
    depts = db.query(Department.id, Department.name, Department.parent_id).all()
    tree = _subtree_ids(depts, [d[0] for d in depts if d[1] == ARTWORK_DEPT_NAME])
    ph_tree = _subtree_ids(depts, [d[0] for d in depts
                                   if d[0] in tree and d[1] == PH_ARTWORK_DEPT_NAME])
    jp_tree = _subtree_ids(depts, [d[0] for d in depts
                                   if d[0] in tree and d[1] == JP_ARTWORK_DEPT_NAME])
    excluded = set(ad.ARTWORK_EXCLUDED_DESIGNERS)
    puhuo = _active_member_names(db, ph_tree) - excluded
    jingpu = _active_member_names(db, jp_tree) - excluded - puhuo
    return {"puhuo": sorted(puhuo), "jingpu": sorted(jingpu)}


def ph_artwork_designer_names(db: Session) -> List[str]:
    """铺货美工 =「美工部/铺货美工」在职成员。"""
    return artwork_roster(db)["puhuo"]


def jp_artwork_designer_names(db: Session) -> List[str]:
    """See the collaboration README for environment and data scope."""
    return artwork_roster(db)["jingpu"]


def artwork_manager_user_ids(db: Session) -> Set[int]:
    """美工负责人 =「美工部」组长(部门管理里勾的 head_user_ids;子部门组长不算)。"""
    def _load() -> Set[int]:
        out: Set[int] = set()
        rows = db.query(Department.head_user_ids).filter(
            Department.name == ARTWORK_DEPT_NAME).all()
        for (heads,) in rows:
            if isinstance(heads, list):
                out.update(h for h in heads if isinstance(h, int))
        return out

    return set(_cached("artwork_managers", _load))
