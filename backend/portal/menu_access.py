"""菜单访问控制 — 让 endpoint 权限跟「菜单 ACL」联动。

设计:
- 每个 admin endpoint 声明自己归属哪个菜单(menu_key)。
- 用户能否调用该 endpoint = 用户能否在前端看到该菜单。
- admin 永远通过(短路)。
- 普通员工:命中该菜单的部门 ACL 或用户 ACL 即可。

** ACL 重构后 **:
- 严格 admin 判定统一走 `auth.dependencies.require_admin`(strict)。
- 本模块的 `require_admin_only` 已删除;管理类端点统一用 `require_admin`,
  保证 role.code == "admin" 才能进。
"""
from typing import Callable
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user, oauth2_scheme
from auth.utils import is_admin


def require_menu(menu_key: str) -> Callable:
    """工厂:返回一个 FastAPI dependency,要求用户能访问 menu_key 对应的菜单。

    示例:
        @router.get("/foo")
        def foo(_: User = Depends(require_menu("warehouse_bi"))):
            ...
    """
    def _dep(
        current_user: User = Depends(get_current_active_user),
        db: Session = Depends(get_db),
    ) -> User:
        if is_admin(current_user):
            return current_user
        
        from portal.router import get_user_visible_menu_keys
        visible = get_user_visible_menu_keys(current_user, db)
        if menu_key not in visible:
            raise HTTPException(403, f"无访问「{menu_key}」菜单的权限")
        return current_user
    return _dep


def require_menu_eager(menu_key: str | tuple[str, ...]) -> Callable:
    """See the collaboration README for environment and data scope."""
    menu_keys = (menu_key,) if isinstance(menu_key, str) else menu_key

    def _dep(token: str = Depends(oauth2_scheme)) -> User:
        from database import SessionLocal  
        from auth.utils import decode_access_token

        credentials_exception = HTTPException(
            status_code=401, detail="无效的认证凭据",
            headers={"WWW-Authenticate": "Bearer"},
        )
        payload = decode_access_token(token)
        if payload is None:
            raise credentials_exception
        sub = payload.get("sub")
        if sub is None:
            raise credentials_exception
        try:
            user_id = int(sub)
        except (TypeError, ValueError):
            raise credentials_exception

        s = SessionLocal()
        try:
            user = s.query(User).options(joinedload(User.role)).filter(User.id == user_id).first()
            if user is None:
                raise credentials_exception
            if not user.is_active:
                raise HTTPException(status_code=403, detail="账户已被禁用")
            if is_admin(user):
                return user
            from portal.router import get_user_visible_menu_keys
            visible = get_user_visible_menu_keys(user, s)
            if not any(key in visible for key in menu_keys):
                raise HTTPException(403, f"无访问「{'/'.join(menu_keys)}」菜单的权限")
            return user
        finally:
            s.close()   
    return _dep


def require_any_menu(*menu_keys: str) -> Callable:
    """工厂:返回一个 FastAPI dependency,命中 menu_keys 中任一菜单即通过。

    用于一个页面/端点群挂在多个菜单入口下的场景
    (如美工端点同时服务「运营工作台 listing」和「美工工作台 listing_artwork」)。
    """
    def _dep(
        current_user: User = Depends(get_current_active_user),
        db: Session = Depends(get_db),
    ) -> User:
        if is_admin(current_user):
            return current_user
        from portal.router import get_user_visible_menu_keys
        visible = get_user_visible_menu_keys(current_user, db)
        if not any(k in visible for k in menu_keys):
            raise HTTPException(403, f"无访问「{'/'.join(menu_keys)}」菜单的权限")
        return current_user
    return _dep


def require_capability(capability_key: str, denied_message: str) -> Callable:
    """工厂:按 capability 判定的 API 门禁(第 4 批切换入口)。

    与 require_menu 的区别:菜单 key 回答「侧栏显不显示」,capability 回答「这个
    接口放不放行」。二者不是一回事 —— 菜单隐藏从来不是 API 授权边界。

    denied_message 显式传入,是为了切换时保持各端点原有的 403 文案不变。
    """
    def _dep(
        current_user: User = Depends(get_current_active_user),
        db: Session = Depends(get_db),
    ) -> User:
        if is_admin(current_user):
            return current_user
        from portal.permission_runtime import capability_allowed
        from portal.router import get_user_visible_menu_keys

        visible = get_user_visible_menu_keys(current_user, db)
        if not capability_allowed(current_user, capability_key, visible):
            raise HTTPException(403, denied_message)
        return current_user
    return _dep


def require_amz_access(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> User:
    """See the collaboration README for environment and data scope."""
    if is_admin(current_user):
        return current_user
    from portal.permission_runtime import capability_allowed
    from portal.router import get_user_visible_menu_keys
    visible = get_user_visible_menu_keys(current_user, db)
    if capability_allowed(current_user, "amz.shared_legacy_api", visible):
        return current_user
    raise HTTPException(403, "无访问相关亚马逊业务页面的权限")
