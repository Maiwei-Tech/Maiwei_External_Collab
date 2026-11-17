"""飞书消息端点的 pydantic schema。"""
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


ReceiveIdType = Literal['email', 'user_id', 'open_id', 'union_id', 'chat_id']


class SendTextRequest(BaseModel):
    receive_id: str = Field(..., description="接收方 ID,默认按 email 解释")
    text: str = Field(..., min_length=1, description="消息正文(明文文本)")
    receive_id_type: ReceiveIdType = Field(
        'email',
        description="receive_id 的解释方式 (email/user_id/open_id/union_id/chat_id)",
    )


class SendTextResponse(BaseModel):
    ok: bool
    message_id: Optional[str] = None
    error: Optional[str] = None
    code: Optional[int] = None


class MyAvatarResponse(BaseModel):
    ok: bool
    url: Optional[str] = Field(None, description="飞书头像 240×240 公网直链;ok=false 时为 null")


class AvatarsRequest(BaseModel):
    """按门户 users.id 批量反查头像。

    上限 50 是刻意的:这个端点的唯一用途是给「点歌记录」那一屏(当前队列 + 最近 50 条)
    配头像,一屏最多 50 个不同的人。不设上限就等于给管理员开了一个批量拉全员头像的口子。
    """
    userIds: List[int] = Field(..., min_length=1, max_length=50,
                               description="门户 users.id 列表,最多 50 个")


class AvatarsResponse(BaseModel):
    avatars: Dict[str, str] = Field(
        default_factory=dict,
        description="{users.id(字符串): 头像直链};没映射到飞书账号 / 没设头像的人直接不出现",
    )
