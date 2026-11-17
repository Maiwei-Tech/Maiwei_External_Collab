"""auth.utils — 密码哈希 / JWT / 管理员判定。

ACL 重构后,本模块极简化:
- 不再有 has_permission / get_user_permissions / get_data_rules 这套
  per-permission-code 的判定(全系统只用 is_admin + 部门/店铺/菜单 ACL)。
"""
import bcrypt
from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import JWTError, jwt
from config import config


ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))


def get_password_hash(password: str) -> str:
    return hash_password(password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, config["auth"]["jwt_secret_key"], algorithm=ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, config["auth"]["jwt_secret_key"], algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None


def decode_access_token(token: str) -> Optional[dict]:
    return decode_token(token)


def token_expires_iso(token: str) -> str:
    """See the collaboration README for environment and data scope."""
    exp = decode_token(token)["exp"]
    return datetime.fromtimestamp(int(exp), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_admin(user) -> bool:
    """检查用户是否是管理员。

    全系统唯一的角色判定 — role.code == "admin" 是特殊值;其他 code 一律按
    普通员工处理。普通员工通过部门 / 店铺 / 菜单 ACL 获得具体权限。
    """
    if not user or not user.role:
        return False
    return user.role.code == "admin"
