"""admin_overview · /api/admin/permission-overview/*

两个端点:
- GET /users          列表(轻量,左栏用)
- GET /users/{id}     单员工详情(右栏用,聚合所有 ACL 状态)

ACL 策略:strict admin only(role.code == "admin")。

聚合逻辑复用现有 utilities,不重写:
- `auth.dept_head.get_head_dept_ids / get_dept_member_ids`  → 组长能力
- `stores.acl.get_user_visible_store_ids`                     → 店铺合集(含组长扩展)
- `portal.acl.user_can_see`                                   → 工具/看板可见性
- `portal.router.get_user_visible_menu_keys`                  → 顶级菜单可见性
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from database import get_db
from auth.models import User, Department, UserAlias, user_departments
from auth.dependencies import require_admin
from auth.utils import is_admin
from auth.dept_head import get_head_dept_ids, get_dept_member_ids
from stores.acl import get_user_visible_store_ids
from stores.models import Store, user_store_acl
from portal.acl import user_can_see
from portal.models import Tool
from portal.router import get_user_visible_menu_keys

from admin_overview.schemas import (
    UserOverviewRow,
    UserOverviewDetail,
    UserBasic,
    DeptInfo,
    StoreInfo,
    HeadExtension,
    VisibleResourceRef,
)

router = APIRouter(
    prefix="/api/admin/permission-overview",
    tags=["权限总览(admin)"],
)




def _is_head_of(user_id: int, dept: Department) -> bool:
    if not dept.head_user_ids:
        return False
    try:
        return user_id in dept.head_user_ids
    except TypeError:
        return False


def _via_label(user: User, item_depts, item_users) -> str:
    """算出 user_can_see 是通过哪条命中:admin / user_acl / dept_acl"""
    if is_admin(user):
        return "admin"
    if item_users and user.id in {u.id for u in item_users}:
        return "user_acl"
    return "dept_acl"




@router.get("/users", response_model=List[UserOverviewRow])
def list_user_overview(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """左栏列表:全部 active 员工 + 关键数字。

    性能:50 人内一次性查询 + N+1 不严重(每人查 store_count / alias_count 各 1 次);
    真要扩大可改成 GROUP BY 一把梭。
    """
    
    users = (
        db.query(User)
        .options(joinedload(User.role), joinedload(User.departments))
        .order_by(User.id)
        .all()
    )

    
    store_counts = dict(
        db.query(user_store_acl.c.user_id, _count_aggr(user_store_acl.c.store_id))
        .group_by(user_store_acl.c.user_id)
        .all()
    )
    alias_counts = dict(
        db.query(UserAlias.user_id, _count_aggr(UserAlias.alias))
        .group_by(UserAlias.user_id)
        .all()
    )

    
    head_user_set: set[int] = set()
    for d in db.query(Department).filter(Department.head_user_ids.isnot(None)).all():
        try:
            for uid in (d.head_user_ids or []):
                head_user_set.add(int(uid))
        except TypeError:
            continue

    rows: List[UserOverviewRow] = []
    for u in users:
        rows.append(
            UserOverviewRow(
                id=u.id,
                username=u.username,
                full_name=u.full_name or "",
                role_code=u.role.code if u.role else None,
                dept_names=[d.name for d in (u.departments or [])],
                store_count=int(store_counts.get(u.id, 0)),
                alias_count=int(alias_counts.get(u.id, 0)),
                is_dept_head=(u.id in head_user_set),
                is_active=u.is_active,
            )
        )
    return rows


@router.get("/users/{user_id}", response_model=UserOverviewDetail)
def get_user_overview(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """单员工详情 — 给右栏用。聚合 7 块信息:
    user / departments / stores / aliases / head_of_depts + head_extension /
    visible_menus / visible_tools.
    """
    user = (
        db.query(User)
        .options(joinedload(User.role), joinedload(User.departments))
        .filter(User.id == user_id)
        .first()
    )
    if not user:
        raise HTTPException(404, "用户不存在")

    
    departments: List[DeptInfo] = []
    for d in user.departments or []:
        departments.append(
            DeptInfo(id=d.id, name=d.name, is_head_here=_is_head_of(user.id, d))
        )

    
    head_dept_ids = get_head_dept_ids(user, db)
    head_depts_objs = (
        db.query(Department).filter(Department.id.in_(head_dept_ids)).all()
        if head_dept_ids else []
    )
    head_of_depts = [
        DeptInfo(id=d.id, name=d.name, is_head_here=True) for d in head_depts_objs
    ]

    
    own_store_ids = [
        r[0] for r in
        db.query(user_store_acl.c.store_id).filter(user_store_acl.c.user_id == user.id).all()
    ]
    own_stores = (
        db.query(Store).filter(Store.id.in_(own_store_ids)).all()
        if own_store_ids else []
    )
    stores = [
        StoreInfo(id=s.id, name=s.name, platform=s.platform, region=s.region)
        for s in own_stores
    ]

    
    extension_member_ids: set[int] = set()
    for dept_id in head_dept_ids:
        extension_member_ids |= get_dept_member_ids(dept_id, db)
    extension_member_ids.discard(user.id)  
    
    if extension_member_ids:
        extra_stores = (
            db.query(user_store_acl.c.store_id)
            .filter(user_store_acl.c.user_id.in_(extension_member_ids))
            .distinct().all()
        )
        extra_store_ids = {r[0] for r in extra_stores} - set(own_store_ids)
    else:
        extra_store_ids = set()
    head_extension = HeadExtension(
        extra_member_count=len(extension_member_ids),
        extra_store_count=len(extra_store_ids),
    )

    
    aliases = [
        r[0] for r in
        db.query(UserAlias.alias).filter(UserAlias.user_id == user.id).all()
    ]

    
    visible_menus = sorted(get_user_visible_menu_keys(user, db))

    
    tools = db.query(Tool).order_by(Tool.sort, Tool.id).all()
    visible_tools: List[VisibleResourceRef] = []
    for t in tools:
        if user_can_see(user, t.departments, t.users):
            visible_tools.append(
                VisibleResourceRef(
                    id=t.id, name=t.name,
                    via=_via_label(user, t.departments, t.users),
                )
            )

    return UserOverviewDetail(
        user=UserBasic(
            id=user.id,
            username=user.username,
            full_name=user.full_name or "",
            role_code=user.role.code if user.role else None,
            is_active=user.is_active,
        ),
        departments=departments,
        stores=stores,
        aliases=aliases,
        head_of_depts=head_of_depts,
        head_extension=head_extension,
        visible_menus=visible_menus,
        visible_tools=visible_tools,
    )




def _count_aggr(col):
    """SQLAlchemy COUNT(col) — 局部 helper,避免顶部 import。"""
    from sqlalchemy import func
    return func.count(col)
