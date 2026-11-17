"""This module intentionally includes archived Stores without changing shared BI ACL."""
from fastapi import Depends, HTTPException
from sqlalchemy import or_, select, union
from auth.dependencies import get_current_active_user
from auth.models import user_departments
from auth.utils import is_admin
from auth.dept_head import get_member_ids_under_user_as_head
from database import get_db
from portal.models import MenuDeptAcl, MenuUserAcl
from stores.models import Store, user_store_acl
from .models import StoreProfile


def load_request_duties(user=Depends(get_current_active_user), db=Depends(get_db)):
    
    
    keys = ("store_lifecycle_manage", "store_lifecycle_finance", "store_lifecycle_ads")
    departments = select(user_departments.c.department_id).where(user_departments.c.user_id == user.id)
    direct = select(MenuUserAcl.menu_key).where(MenuUserAcl.user_id == user.id, MenuUserAcl.menu_key.in_(keys))
    by_dept = select(MenuDeptAcl.menu_key).where(MenuDeptAcl.department_id.in_(departments), MenuDeptAcl.menu_key.in_(keys))
    user._store_lifecycle_duties = set(db.execute(union(direct, by_dept)).scalars())


def settings():
    from config import config
    value = config.get('store_lifecycle', {})
    return value if isinstance(value, dict) else {}


def has_capability(user, capability):
    if not getattr(user, 'is_active', False):
        return False
    if capability == 'configure':
        return is_admin(user)
    if capability == 'manage' and is_admin(user):
        return True
    aliases = {'manage': 'manager_group_ids', 'finance': 'finance_group_ids', 'ads': 'ads_group_ids'}
    if capability not in aliases:
        return False
    if f"store_lifecycle_{capability}" in getattr(user, "_store_lifecycle_duties", ()):
        return True
    cfg = settings()
    ids = cfg.get(f'{capability}_role_group_ids', cfg.get(aliases[capability], []))
    if not isinstance(ids, list):
        return False
    group = getattr(getattr(user, 'role', None), 'role_group_id', None)
    return group is not None and any(str(group) == str(value) for value in ids)


def require_capability(user, capability):
    if not has_capability(user, capability):
        raise HTTPException(403, '缺少该业务动作职责')


def visible_store_ids(db, user):
    if not getattr(user, 'is_active', False):
        return []
    query = db.query(Store.id)
    if not is_admin(user):
        members = get_member_ids_under_user_as_head(user, db)
        query = query.join(user_store_acl, user_store_acl.c.store_id == Store.id).filter(user_store_acl.c.user_id.in_(members))
    return sorted({row[0] for row in query.all()})


def visible_profiles_query(db, user):
    ids = visible_store_ids(db, user)
    temporary = StoreProfile.portal_store_id.is_(None)
    if not has_capability(user, 'manage'):
        temporary = temporary & (StoreProfile.applicant_user_id == user.id)
    if not getattr(user, 'is_active', False):
        return db.query(StoreProfile).filter(False)
    return db.query(StoreProfile).filter(or_(StoreProfile.portal_store_id.in_(ids), temporary))


def visible_profile_ids(db, user):
    return [row.id for row in visible_profiles_query(db, user).all()]


def get_profile(db, user, profile_id, *, lock=False):
    query = visible_profiles_query(db, user).filter(StoreProfile.id == profile_id)
    if lock:
        query = query.with_for_update()
    profile = query.first()
    if profile is None:
        raise HTTPException(404, '店铺档案不存在或不可访问')
    return profile


def can_record(user, profile):
    return has_capability(user, 'manage') or profile.owner_user_id == user.id or (profile.portal_store_id is None and profile.applicant_user_id == user.id)


def require_record(user, profile):
    if not can_record(user, profile):
        raise HTTPException(403, '仅当前负责人或管理职责可登记')


profile_for = get_profile
can_manage = lambda user: has_capability(user, 'manage')
can_finance = lambda user: has_capability(user, 'finance')
can_view_ads = lambda user: has_capability(user, 'ads')
