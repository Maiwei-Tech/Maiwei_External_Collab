from fastapi import Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user, oauth2_scheme
from auth.utils import decode_access_token
from database import get_db
from warehouse_payroll.models import PayrollViewer


def can_access(db, user, *, require_ready=False):
    """Shared by navigation and API. No admin or department bypass."""
    if user is None or not user.is_active:
        return False
    try:
        
        with db.begin_nested():
            return db.get(PayrollViewer, user.id) is not None
    except SQLAlchemyError:
        if require_ready:
            raise HTTPException(503, {"code": "WAREHOUSE_PAYROLL_NOT_READY",
                                      "message": "临时工工资模块尚未完成迁移或数据库暂不可用"}) from None
        return False


def require_payroll_user(token: str = Depends(oauth2_scheme),
                         user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(401, "无效的认证凭据")
    if payload.get("imp") or payload.get("act"):
        raise HTTPException(403, "临时工工资不支持员工视角代看，请使用本人账号")
    if not can_access(db, user, require_ready=True):
        raise HTTPException(403, "没有临时工工资查看权限")
    return user
