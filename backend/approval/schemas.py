"""Approval API schemas."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class GroupIn(BaseModel):
    name: str
    sortOrder: int = 0
    isActive: bool = True


class TemplateCreateIn(BaseModel):
    name: str
    groupId: Optional[int] = None
    icon: str = ""
    description: str = ""


class DraftIn(BaseModel):
    baseConfig: Dict[str, Any]
    formSchema: Dict[str, Any]
    flowSchema: Dict[str, Any]
    settings: Dict[str, Any] = {}


class InstanceCreateIn(BaseModel):
    templateId: int
    versionId: Optional[int] = None
    formData: Dict[str, Any] = {}
    onBehalfOfUid: Optional[int] = None


class TaskActionIn(BaseModel):
    opinion: str = ""
    attachments: List[dict] = []


class RejectIn(TaskActionIn):
    targetNodeKey: Optional[str] = None


class TransferIn(BaseModel):
    targetUid: int
    opinion: str = ""


class AddSignIn(BaseModel):
    targetUids: List[int]
    mode: str = "parallel"


class CommentIn(BaseModel):
    text: str = ""
    attachments: List[dict] = []
