"""auth 包入口 — 只 re-export 常用模型、schema 与依赖。

ACL 重构后,Permission / DataRule 相关 schema/model 已删除,不再 export。
"""
from auth.models import User, RoleGroup, Role
from auth.schemas import (
    LoginRequest, TokenResponse, UserCreate, UserUpdate, UserResponse,
    RoleGroupCreate, RoleGroupUpdate, RoleGroupResponse,
    RoleCreate, RoleUpdate, RoleResponse,
)
from auth.router import router as auth_router
from auth.users import router as users_router
from auth.role_groups import router as role_groups_router
from auth.roles import router as roles_router
from auth.dependencies import get_current_user, get_current_active_user, require_admin
from auth.utils import (
    verify_password, get_password_hash, create_access_token,
    is_admin,
)
