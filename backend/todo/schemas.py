from typing import Optional, Literal, List
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Priority = Literal['low', 'normal', 'high']
Status = Literal['pending', 'done']




class SubtaskCreate(BaseModel):
    title: str


class SubtaskUpdate(BaseModel):
    title: Optional[str] = None
    completed: Optional[bool] = None
    sort_order: Optional[int] = None


class SubtaskOut(BaseModel):
    id: int
    todo_id: int
    title: str
    completed: bool
    sort_order: int

    class Config:
        from_attributes = True




class TodoListCreate(BaseModel):
    name: str
    icon: Optional[str] = None
    color: Optional[str] = None  


class TodoListUpdate(BaseModel):
    name: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None


class TodoListOut(BaseModel):
    id: int
    name: str
    icon: Optional[str] = None
    color: Optional[str] = None
    sort_order: int
    
    task_count: int = 0

    class Config:
        from_attributes = True




class TodoBase(BaseModel):
    title: str
    description: Optional[str] = None
    due_at: Optional[datetime] = None
    priority: Priority = 'normal'
    list_id: Optional[int] = None


class TodoCreate(TodoBase):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=10000)
    attachment_ids: List[str] = Field(default_factory=list, max_length=10)

    @field_validator('title')
    @classmethod
    def nonblank_title(cls, value):
        if not value.strip():
            raise ValueError('标题不能为空')
        return value.strip()

    @field_validator('due_at')
    @classmethod
    def local_due_at(cls, value):
        if value is not None and value.tzinfo is not None:
            return value.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        return value


class TodoUpdate(BaseModel):
    
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=10000)
    due_at: Optional[datetime] = None
    priority: Optional[Priority] = None
    list_id: Optional[int] = None
    status: Optional[Status] = None

    @field_validator('title', 'priority', 'status')
    @classmethod
    def nonnull_fields(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError('该字段不能为空')
        return value.strip()

    _local_due_at = field_validator('due_at')(TodoCreate.local_due_at.__func__)


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    todo_id: Optional[int] = None
    filename: str
    media_type: str
    size: int


class DispatchInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_by_id: Optional[int] = None
    source_name: str
    source_url: Optional[str] = None
    notification_status: str
    notification_error: Optional[str] = None
    notified_at: Optional[datetime] = None


class WorkflowInfo(BaseModel):
    module: Literal['digital_work', 'monthly_targets', 'supply_chain_reference']
    entity_id: int
    path: str


class TodoOut(TodoBase):
    id: int
    user_id: int
    status: Status
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    subtasks: List[SubtaskOut] = []  
    attachments: List[AttachmentOut] = Field(default_factory=list)
    dispatch: Optional[DispatchInfo] = None
    workflow: Optional[WorkflowInfo] = None

    class Config:
        from_attributes = True


class TodoNotification(BaseModel):
    """铃当用 - 包含派生字段(是否逾期、距到期分钟数)。"""
    id: int
    title: str
    due_at: datetime
    priority: Priority
    is_overdue: bool
    minutes_until_due: int  


class DispatchInput(TodoCreate):
    model_config = ConfigDict(extra='forbid')
    
    list_id: None = None
    external_id: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.:@-]+$')
    assignee_user_id: Optional[int] = Field(default=None, gt=0)
    assignee_username: Optional[str] = Field(default=None, min_length=1, max_length=50)
    source_url: Optional[str] = Field(default=None, max_length=2000)
    attachment_ids: List[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode='after')
    def one_recipient(self):
        if (self.assignee_user_id is None) == (self.assignee_username is None):
            raise ValueError('assignee_user_id 和 assignee_username 必须且只能填写一项')
        if len(set(self.attachment_ids)) != len(self.attachment_ids):
            raise ValueError('附件不能重复')
        return self

    @field_validator('source_url')
    @classmethod
    def safe_source_url(cls, value):
        if not value:
            return None
        if any(ord(c) < 33 or ord(c) == 127 for c in value):
            raise ValueError('来源链接不能包含空白或控制字符')
        try:
            parsed = urlsplit(value)
            if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError()
            parsed.port
        except ValueError:
            raise ValueError('来源链接必须是无账号密码的 HTTP(S) 地址') from None
        return value


class RetryNotification(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirm_resend: bool = False


class DispatchOut(BaseModel):
    id: int
    todo_id: Optional[int]
    external_id: str
    created: bool
    title: str
    assignee_user_id: int
    assignee_name: str
    source_name: str
    created_at: datetime
    status: Literal['pending', 'done', 'deleted']
    notification_status: Literal['pending', 'sending', 'sent', 'failed', 'unknown', 'skipped']
    notification_error: Optional[str] = None
    notified_at: Optional[datetime] = None
    todo: Optional[TodoOut] = None
