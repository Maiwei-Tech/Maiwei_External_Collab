"""messages.schemas — 站内消息的请求/响应模型。"""
from typing import List, Optional, Literal
from datetime import datetime
from pydantic import BaseModel, Field

from shipping.schemas import ShippingNotification
from todo.schemas import TodoNotification



class MessageBase(BaseModel):
    title: str
    content: str
    recipient_type: Literal["all", "dept", "user"] = "all"
    recipient_ids: Optional[List[int]] = None  
    popup: bool = False
    push_feishu: bool = False
    is_active: bool = True
    publish_at: Optional[datetime] = None


class MessageCreate(MessageBase):
    pass


class MessageUpdate(MessageBase):
    pass


class MessageOut(MessageBase):
    id: int
    sender_id: Optional[int] = None
    feishu_pushed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True



class MessageReadUser(BaseModel):
    user_id: int
    username: str
    full_name: Optional[str] = None
    read_at: Optional[datetime] = None  


class MessageReadsOut(BaseModel):
    message_id: int
    total: int
    read_count: int
    unread_count: int
    read: List[MessageReadUser]
    unread: List[MessageReadUser]



class MyMessageOut(BaseModel):
    id: int
    title: str
    content: str
    popup: bool
    is_read: bool = False
    sender_name: Optional[str] = None
    created_at: Optional[datetime] = None


class AiGenerationNotification(BaseModel):
    job_id: int
    title: str
    
    engine: Literal["legacy", "vnext"] = "legacy"
    status: str
    outcome: str = ""
    images_ok: int = 0
    images_total: int = 0
    error_message: str = ""
    finished_at: Optional[datetime] = None


class NoticeSummaryOut(BaseModel):
    todos: List[TodoNotification] = Field(default_factory=list)
    messages: List[MyMessageOut] = Field(default_factory=list)
    message_unread: int = 0
    popup_message: Optional[MyMessageOut] = None
    shipping_notifications: List[ShippingNotification] = Field(default_factory=list)
    ai_generation_notifications: List[AiGenerationNotification] = Field(default_factory=list)
    ai_generation_unread: int = 0
    
    ai_generation_unread_vnext: int = 0
