"""See the collaboration README for environment and data scope."""
from typing import List, Optional, Iterable
from auth.models import User, Department
from auth.utils import is_admin


def user_can_see(
    user: User,
    item_depts: Optional[Iterable[Department]],
    item_users: Optional[Iterable[User]] = None,
) -> bool:
    """user 是否可见某资源(Tool / IframeApp)。

    Args:
        user: 当前登录用户
        item_depts: 资源绑定的部门列表(空 list / None 都可)
        item_users: 资源绑定的用户列表(可选;新增 user-level ACL 后使用)

    Returns:
        bool:可见 True,不可见 False
    """
    if is_admin(user):
        return True

    
    if item_users:
        item_user_ids = {u.id for u in item_users}
        if user.id in item_user_ids:
            return True

    
    if item_depts:
        user_dept_ids = {d.id for d in (user.departments or [])}
        
        if not user_dept_ids and getattr(user, "department_id", None):
            user_dept_ids = {user.department_id}
        if user_dept_ids:
            item_ids = {d.id for d in item_depts}
            if user_dept_ids & item_ids:
                return True

    
    return False
