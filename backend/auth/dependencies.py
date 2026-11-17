from typing import Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session, joinedload
from database import get_db
from auth.models import User
from auth.utils import decode_access_token, is_admin

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception

    user_id: str = payload.get("sub")
    if user_id is None:
        raise credentials_exception

    user = db.query(User).options(joinedload(User.role)).filter(User.id == int(user_id)).first()
    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账户已被禁用"
        )

    return user


def get_current_active_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_active:
        raise HTTPException(status_code=403, detail="账户已被禁用")
    return current_user


def require_admin(current_user: User = Depends(get_current_active_user)) -> User:
    """全系统唯一的"严格 admin"依赖。

    用法:
        @router.get("/admin-only")
        def x(_: User = Depends(require_admin)):
            ...

    判定:`role.code == "admin"`。其他任何 code(包括拥有 admin_center 菜单
    ACL 的普通员工)都会被拒。

    历史:
    - 旧版有 3 个同名 / 同语义实现(main.py / portal/menu_access.require_admin_only
      / auth/{users,roles,role_groups,permissions}.py 里 `require_admin = require_menu("admin_center")` 别名),
      语义参差。ACL 重构后统一到本函数,删除所有副本和别名。
    """
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return current_user


def authenticate_eager(token: str) -> tuple[int, str]:
    """同步验 token + 拉 user,short session,立即关。

    给流式 endpoint 用 — 不能用 yield-based get_db,否则 session 持续整个流。
    返回 (user_id, display_name),detached,不带 ORM relationships。

    跟 get_current_user 行为一致(401 同样的 message),但:
      - 不接 Depends(get_db) — 自己开 SessionLocal 短 session,验完即关
      - 不需要 joinedload(User.role)(流式 endpoint 仅需 id + name)
      - sub 解码加 try/except(顺手修 1.6 ⚠️ ValueError → 500 → 401)
    """
    from database import SessionLocal  

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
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
        user = s.query(User).filter(User.id == user_id).first()
        if user is None:
            raise credentials_exception
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="账户已被禁用",
            )
        return user.id, (getattr(user, "full_name", None) or user.username or "")
    finally:
        s.close()
