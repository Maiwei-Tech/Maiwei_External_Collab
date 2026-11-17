"""文档中心 Pydantic schema。

doc_type 不在 Create/Update 里接收 —— 一律后端从 url 派生(权威),前端只做实时预览。
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class DocumentOut(BaseModel):
    id: int
    title: str
    url: str
    doc_type: str
    category: str
    description: Optional[str] = None
    sort: int
    created_at: datetime
    updated_at: datetime


class DocumentCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    url: str = Field(..., min_length=1, max_length=1000)
    category: Optional[str] = Field(None, max_length=80)  
    description: Optional[str] = None
    sort: int = 0


class DocumentUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    url: Optional[str] = Field(None, min_length=1, max_length=1000)
    category: Optional[str] = Field(None, max_length=80)
    description: Optional[str] = None
    sort: Optional[int] = None


class WorkflowDocumentRef(BaseModel):
    association_id: int
    id: int
    title: str
    url: str
    doc_type: str
    category: str
    description: Optional[str] = None
    sort: int


class WorkflowNodeLinkOut(BaseModel):
    id: int
    node_id: int
    label: str
    url: str
    link_type: str
    description: Optional[str] = None
    sort: int
    is_primary: bool


class WorkflowNodeLinkCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=1, max_length=1000)
    link_type: str = Field("external", max_length=40)
    description: Optional[str] = None
    sort: int = 0
    is_primary: bool = False


class WorkflowNodeLinkUpdate(BaseModel):
    label: Optional[str] = Field(None, min_length=1, max_length=120)
    url: Optional[str] = Field(None, min_length=1, max_length=1000)
    link_type: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = None
    sort: Optional[int] = None
    is_primary: Optional[bool] = None


class WorkflowNodeDocumentCreate(BaseModel):
    document_id: int
    sort: int = 0


class WorkflowNodeDocumentUpdate(BaseModel):
    document_id: Optional[int] = None
    sort: Optional[int] = None


class WorkflowNodeDocumentOut(BaseModel):
    id: int
    node_id: int
    document: WorkflowDocumentRef
    sort: int


class WorkflowNodeBase(BaseModel):
    slug: str = Field(..., min_length=1, max_length=80)
    guide_type: str = Field("ops", max_length=20)
    title: str = Field(..., min_length=1, max_length=120)
    summary: str = Field("", max_length=300)
    stage: str = Field("", max_length=40)
    owner_roles: List[str] = Field(default_factory=list)
    systems: List[str] = Field(default_factory=list)
    manual_action: str = ""
    automation_action: str = ""
    inputs: str = ""
    outputs: str = ""
    pitfalls: str = ""
    content_markdown: str = ""
    sort: int = 0
    is_active: bool = True


class WorkflowNodeCreate(WorkflowNodeBase):
    pass


class WorkflowNodeUpdate(BaseModel):
    slug: Optional[str] = Field(None, min_length=1, max_length=80)
    guide_type: Optional[str] = Field(None, max_length=20)
    title: Optional[str] = Field(None, min_length=1, max_length=120)
    summary: Optional[str] = Field(None, max_length=300)
    stage: Optional[str] = Field(None, max_length=40)
    owner_roles: Optional[List[str]] = None
    systems: Optional[List[str]] = None
    manual_action: Optional[str] = None
    automation_action: Optional[str] = None
    inputs: Optional[str] = None
    outputs: Optional[str] = None
    pitfalls: Optional[str] = None
    content_markdown: Optional[str] = None
    sort: Optional[int] = None
    is_active: Optional[bool] = None


class WorkflowNodeOut(WorkflowNodeBase):
    id: int
    links: List[WorkflowNodeLinkOut] = Field(default_factory=list)
    documents: List[WorkflowDocumentRef] = Field(default_factory=list)


class WorkflowNodeReorder(BaseModel):
    guide_type: str = Field("ops", max_length=20)
    node_ids: List[int]


class TrainingPathStepOut(BaseModel):
    id: int
    path_id: int
    node_id: int
    title_override: Optional[str] = None
    training_note: str
    sort: int
    node: WorkflowNodeOut


class TrainingPathStepCreate(BaseModel):
    node_id: int
    title_override: Optional[str] = Field(None, max_length=120)
    training_note: str = ""
    sort: int = 0


class TrainingPathStepUpdate(BaseModel):
    node_id: Optional[int] = None
    title_override: Optional[str] = Field(None, max_length=120)
    training_note: Optional[str] = None
    sort: Optional[int] = None


class TrainingPathBase(BaseModel):
    slug: str = Field(..., min_length=1, max_length=80)
    title: str = Field(..., min_length=1, max_length=120)
    role: str = Field("", max_length=80)
    description: str = ""
    sort: int = 0
    is_active: bool = True


class TrainingPathCreate(TrainingPathBase):
    pass


class TrainingPathUpdate(BaseModel):
    slug: Optional[str] = Field(None, min_length=1, max_length=80)
    title: Optional[str] = Field(None, min_length=1, max_length=120)
    role: Optional[str] = Field(None, max_length=80)
    description: Optional[str] = None
    sort: Optional[int] = None
    is_active: Optional[bool] = None


class TrainingPathOut(TrainingPathBase):
    id: int
    steps: List[TrainingPathStepOut] = Field(default_factory=list)
