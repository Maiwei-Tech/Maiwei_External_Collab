"""组装请求 / 响应模型。

响应用 Dict[str, Any] 的地方是有意的 —— 挂了 response_model 又漏声明字段时
FastAPI 会**静默丢掉**(约定 §五①,receiving/schemas.py:51-52 有同款警告)。
本模块响应字段少且稳定,全部显式声明。
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


EVENTS = ("start", "finish")


class TokenIssueResponse(BaseModel):
    board_no: str
    token: str
    expires_at: str
    
    path: str
    
    base: str
    
    qc_owner_name: Optional[str] = None
    qc_owner_user_id: Optional[int] = None


class AssemblyStartRequest(BaseModel):
    
    
    
    model_config = ConfigDict(str_strip_whitespace=True)

    
    table_no: str = Field(min_length=1, max_length=32)
    
    
    operator_name: str = Field(min_length=1, max_length=64)


class BoardStateResponse(BaseModel):
    """See the collaboration README for environment and data scope."""

    board_no: str
    status: str                        
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    table_no: Optional[str] = None
    operator_name: Optional[str] = None
    
    
    plan: Optional[Dict[str, Any]] = None
    
    
    
    lines: List[str] = []


class AssemblyPlanItem(BaseModel):
    """板上一种交付 SKU。数量与难度都来自 047,组装侧只读不算。"""

    unit_id: Optional[int] = None
    po_urgent: bool = False
    po_urgency_error: bool = False
    sku: Optional[str] = None
    product_name: Optional[str] = None
    kind: Optional[str] = None                 
    
    qty: Optional[int] = None
    
    
    pack_grade: Optional[str] = None
    
    assembly_exception_reports: List[Dict[str, Any]] = Field(default_factory=list)
    exception_ids: List[int] = Field(default_factory=list)


class AssemblyRecordOut(BaseModel):
    """一行 = 本次组装；周转板复用时按已有事件区分历史。"""

    board_no: str
    round_id: int
    status: str                                
    table_no: Optional[str] = None
    operator_name: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    
    duration_seconds: Optional[int] = None
    items: List[AssemblyPlanItem] = []
    
    total: Optional[int] = None
    items_state: Literal["ready", "error", "unlinked"] = "unlinked"
    items_partial: bool = False
    items_lost: bool = False  


class AssemblyEventResponse(BaseModel):
    board_no: str
    event: str
    status: str
    happened_at: str
    
    board_synced: bool
