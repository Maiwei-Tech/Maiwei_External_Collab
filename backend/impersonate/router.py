"""impersonate.router — 管理员「以员工视角查看(impersonation / view-as)」。

安全模型(详见 PR 说明):
- 降级**全部在服务端强制**:start 签发一个 `sub`/`user_id` 都指向被查看员工的 JWT,
  额外带 `act`(真实管理员)+ `imp=True`。之后所有现有鉴权(get_current_user 读 sub、
  get_current_user_for_pure 读 user_id、菜单/数据 ACL)自动按员工身份降级,业务代码零改动。
- 只有真实管理员能 start(`require_admin`;视角中 current_user=员工 → 自动拒,无法链式)。
- 不能以自己的视角查看。
- 视角 token 短时效(2h)、不自动续期(SlidingRefreshMiddleware 跳过 imp;refresh-token 拒绝 imp)。
- 唯一回口 stop:从 token 的 `act.sub` 取回管理员,二次校验其仍是有效管理员后重签管理员 token。
- 改密等账号安全写操作即使 act-as 也被中间件拦截;每个写操作按 actor 记审计。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from database import get_db
from auth.models import User
from auth.dependencies import require_admin
from auth.utils import create_access_token, decode_access_token, is_admin, token_expires_iso
from impersonate.models import ImpersonationAudit

router = APIRouter(prefix="/api/impersonate", tags=["impersonate"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")




IMPERSONATION_TTL_MINUTES = 120

_AVATAR = "https://avatars.githubusercontent.com/u/44761321"


class StartRequest(BaseModel):
    user_id: int


def _client_ip(request: Request):
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else None


@router.post("/start")
def start_impersonation(
    body: StartRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理员开始以某员工视角查看。返回降级后的 token。"""
    if body.user_id == current_user.id:
        raise HTTPException(status_code=400, detail="不能以自己的视角查看")

    target = (
        db.query(User)
        .options(joinedload(User.role))
        .filter(User.id == body.user_id)
        .first()
    )
    if target is None:
        raise HTTPException(status_code=404, detail="员工不存在")
    if not target.is_active:
        raise HTTPException(status_code=400, detail="该员工账号已被禁用")

    token = create_access_token(
        data={
            "sub": str(target.id),
            "user_id": target.id,
            "username": target.username,
            "act": {"sub": str(current_user.id), "username": current_user.username},
            "imp": True,
        },
        expires_delta=timedelta(minutes=IMPERSONATION_TTL_MINUTES),
    )

    db.add(
        ImpersonationAudit(
            action="start",
            actor_id=current_user.id,
            actor_username=current_user.username,
            target_id=target.id,
            target_username=target.username,
            ip=_client_ip(request),
        )
    )
    db.commit()

    return {
        "success": True,
        "data": {
            "accessToken": token,
            "refreshToken": token + "_refresh",
            "expires": token_expires_iso(token),
            
            "avatar": _AVATAR,
            "username": target.username,
            "nickname": target.full_name or target.username,
            "roles": [target.role.code] if target.role else [],
            "target": {
                "id": target.id,
                "name": target.full_name or target.username,
                "username": target.username,
            },
            "actor": {
                "id": current_user.id,
                "name": current_user.full_name or current_user.username,
            },
        },
    }


@router.post("/stop")
def stop_impersonation(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    """退出视角,重签真实管理员 token(唯一回口)。"""
    payload = decode_access_token(token)
    if not payload or not payload.get("imp"):
        raise HTTPException(status_code=400, detail="当前不在视角模式")

    act = payload.get("act") or {}
    try:
        admin_id = int(act.get("sub"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="视角令牌无效")

    admin = (
        db.query(User)
        .options(joinedload(User.role))
        .filter(User.id == admin_id)
        .first()
    )
    
    if not admin or not admin.is_active or not is_admin(admin):
        raise HTTPException(status_code=403, detail="原管理员身份已失效,请重新登录")

    try:
        target_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        target_id = 0

    new_token = create_access_token(
        data={"sub": str(admin.id), "username": admin.username, "user_id": admin.id}
    )

    db.add(
        ImpersonationAudit(
            action="stop",
            actor_id=admin.id,
            actor_username=admin.username,
            target_id=target_id,
            target_username=payload.get("username"),
            ip=_client_ip(request),
        )
    )
    db.commit()

    return {
        "success": True,
        "data": {
            "accessToken": new_token,
            "refreshToken": new_token + "_refresh",
            "expires": token_expires_iso(new_token),
            "avatar": _AVATAR,
            "username": admin.username,
            "nickname": admin.full_name or admin.username,
            "roles": [admin.role.code] if admin.role else [],
        },
    }


@router.get("/status")
def impersonation_status(token: str = Depends(oauth2_scheme)):
    """当前是否处于视角模式(供前端刷新后渲染横幅)。"""
    payload = decode_access_token(token)
    if payload and payload.get("imp"):
        act = payload.get("act") or {}
        return {
            "success": True,
            "data": {
                "active": True,
                "target_name": payload.get("username"),
                "actor_name": act.get("username"),
            },
        }
    return {"success": True, "data": {"active": False}}
