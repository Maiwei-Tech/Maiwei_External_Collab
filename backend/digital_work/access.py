"""独立需求工具与数字化内部工作台共用对象权限，入口分别授权。"""
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from auth.dependencies import get_current_active_user
from auth.models import Department, User
from auth.utils import is_admin
from database import get_db
from portal.acl import user_can_see
from portal.models import Tool

REQUESTS_ROUTE = "/digital-requests/index"
DIGITAL_DEPARTMENTS = ("数字化", "数字化部", "数字化部门")


def workspace_allowed(user, db, visible_menus=None):
    if is_admin(user):
        return True
    if visible_menus is None:
        from portal.router import get_user_visible_menu_keys
        visible_menus = get_user_visible_menu_keys(user, db)
    if "digital_work" not in visible_menus:
        return False
    from config import config
    if user.id == config.get("digital_work", {}).get("coordinator_user_id"):
        return True
    return db.query(User.id).filter(
        User.id == user.id,
        User.departments.any(Department.name.in_(DIGITAL_DEPARTMENTS)),
    ).first() is not None


def request_tool_allowed(user, db):
    if is_admin(user):
        return True
    tools = db.query(Tool).options(selectinload(Tool.departments), selectinload(Tool.users)).filter(
        Tool.route == REQUESTS_ROUTE, Tool.open_mode == "internal",
    ).all()
    return any(user_can_see(user, tool.departments, tool.users) for tool in tools)


def entry_allowed(user, db):
    return workspace_allowed(user, db) or request_tool_allowed(user, db)


def access(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if entry_allowed(user, db):
        return user
    raise HTTPException(403, "无访问数字化需求工具的权限")


def workspace_access(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if not workspace_allowed(user, db):
        raise HTTPException(403, "数字化工作台仅供已授权的数字化部门成员使用")
    return user
