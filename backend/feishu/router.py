"""See the collaboration README for environment and data scope."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from auth.models import User
from auth.dependencies import get_current_active_user, require_admin
from database import get_db
from feishu.schemas import (
    AvatarsRequest,
    AvatarsResponse,
    MyAvatarResponse,
    SendTextRequest,
    SendTextResponse,
)
from feishu.service import get_avatar_url_by_user_id, send_text
from feishu.user_map import get_feishu_uid

router = APIRouter(prefix="/api/feishu", tags=["飞书"])


@router.post("/send-text", response_model=SendTextResponse)
def post_send_text(
    payload: SendTextRequest,
    _: User = Depends(require_admin),
):
    """发送文本消息给指定用户。

    Body 字段:
    - `receive_id`: 接收方标识(默认按 email 解释,直接填员工邮箱)
    - `text`: 消息正文
    - `receive_id_type`: 可选,email / user_id / open_id / union_id / chat_id

    无论成功失败都返回 HTTP 200 + JSON `{ ok, message_id?, error?, code? }` —
    前端按 `ok` 字段分支即可,不需要处理 4xx/5xx。
    """
    res = send_text(payload.receive_id, payload.text, payload.receive_id_type)
    return SendTextResponse(**res)


@router.get("/my-avatar", response_model=MyAvatarResponse)
def get_my_avatar(current_user: User = Depends(get_current_active_user)):
    """当前登录用户的飞书头像直链 —— 门户导航栏右上角用。

    链路:`User.username`(normalized 手机号) → `user_ids.联系手机` → 飞书 user_id
    → contact API 的 `avatar_240`。查谁只看 token,不接受任何请求参数。

    没匹配到飞书账号 / 这个人没设头像 / 飞书挂了,一律 HTTP 200 + `ok=false`
    (沿用本模块「不抛 4xx,前端按 ok 分支」的约定),前端据此回退本地默认头像。
    """
    uid = get_feishu_uid(current_user.username or "")
    url = get_avatar_url_by_user_id(uid) if uid else None
    return MyAvatarResponse(ok=bool(url), url=url)


@router.post("/avatars", response_model=AvatarsResponse)
def post_avatars(
    payload: AvatarsRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    rows = db.query(User.id, User.username).filter(User.id.in_(payload.userIds)).all()
    avatars: dict[str, str] = {}
    for user_id, username in rows:
        uid = get_feishu_uid(username or "")
        url = get_avatar_url_by_user_id(uid) if uid else None
        if url:
            avatars[str(user_id)] = url
    return AvatarsResponse(avatars=avatars)
