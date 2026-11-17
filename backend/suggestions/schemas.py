from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class SuggestionCreate(BaseModel):
    """匿名提交。刻意只接受内容与分类 —— 没有任何身份字段可填。"""

    content: str = Field(..., min_length=5, max_length=2000)
    category: Optional[str] = Field(None, max_length=40)


class SuggestionAdminUpdate(BaseModel):
    """管理员改处理状态 / 写公开回复。两字段都可单独更新。"""

    status: Optional[str] = Field(None, max_length=20)
    admin_reply: Optional[str] = Field(None, max_length=2000)


class SuggestionAttachmentOut(BaseModel):
    """图片附件的元数据。

    **没有 filename、没有 uploaded_by、没有 mime** —— 原始文件名整个丢弃了
    (见 models.SuggestionAttachment),图一律是 JPEG。`width`/`height` 给前端
    占位防跳动,字节流走 `GET /{sid}/attachments/{aid}`。
    """

    id: int
    width: int
    height: int
    size: int

    class Config:
        from_attributes = True


class SuggestionOut(BaseModel):
    """看板展示用。注意:这里没有、也不可能有提交人字段。"""

    id: int
    category: Optional[str] = None
    content: str
    status: str
    upvotes: int
    admin_reply: Optional[str] = None
    replied_at: Optional[datetime] = None
    created_at: datetime
    attachments: List[SuggestionAttachmentOut] = []

    class Config:
        from_attributes = True
