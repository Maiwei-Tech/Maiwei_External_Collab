"""See the collaboration README for environment and data scope."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


ARRIVAL_STATUSES = ("normal", "partial", "damaged")



COMPANIES = ("迈为", "智汇创富", "火唛", "鼎诺", "众鑫环")


class BarcodeCandidate(BaseModel):
    raw: str
    area: Optional[float] = None      


class StagingLocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class StagingLocationOut(BaseModel):
    id: int
    name: str


class LookupRequest(BaseModel):
    """只查不写。candidates(解码结果)与 manual_no(手输单号或 PO)二选一。"""

    candidates: List[BarcodeCandidate] = []
    manual_no: Optional[str] = None
    parent_logistics_no: Optional[str] = Field(default=None, max_length=128)
    parent_confirmed: bool = False
    parent_confirmation_note: Optional[str] = Field(default=None, max_length=500)


class PrecheckResponse(BaseModel):
    """第一步的判重结果 —— 只查本地登记表,不含采购单匹配信息。"""

    logistics_no: str
    no_source: str                     
    duplicate: bool = False
    duplicate_info: Optional[Dict[str, Any]] = None
    registration_cancelled: bool = False
    verified_logistics_numbers: List[str] = Field(default_factory=list)
    resolved_from_po: Optional[str] = None
    
    note: Optional[str] = None
    parent_logistics_no: Optional[str] = None
    identity_status: str = "new"
    identity_note: Optional[str] = None
    family_packages: List[Dict[str, Any]] = Field(default_factory=list)
    needs_parent_number: bool = False


class LookupResponse(BaseModel):
    logistics_no: str
    no_source: str                     
    match_status: str                  
    matched_orders: List[Dict[str, Any]] = []
    order_progress: List[Dict[str, Any]] = Field(default_factory=list)
    goods_progress: List[Dict[str, Any]] = Field(default_factory=list)
    is_resupply: bool = False
    resolution_id: Optional[int] = None
    
    
    resupply: Optional[Dict[str, Any]] = None
    duplicate: bool = False            
    duplicate_info: Optional[Dict[str, Any]] = None
    registration_cancelled: bool = False
    verified_logistics_numbers: List[str] = Field(default_factory=list)
    resolved_from_po: Optional[str] = None   
    note: Optional[str] = None               
    parent_logistics_no: Optional[str] = None
    identity_status: str = "new"
    identity_note: Optional[str] = None
    family_packages: List[Dict[str, Any]] = Field(default_factory=list)
    needs_parent_number: bool = False


class PackageRegisterRequest(BaseModel):
    """确认页提交。单号沿用 lookup 已定的那个,不再重新挑码。"""

    logistics_no: str = Field(min_length=1, max_length=128)
    no_source: str = "barcode_client"
    staging_location: str = Field(min_length=1, max_length=64)
    arrival_status: str = "normal"
    
    
    
    company: Optional[str] = None
    remark: Optional[str] = None
    label_photo_url: Optional[str] = None
    package_photo_url: Optional[str] = None
    parent_logistics_no: Optional[str] = Field(default=None, max_length=128)
    parent_confirmed: bool = False
    parent_confirmation_note: Optional[str] = Field(default=None, max_length=500)


class PackageRegisterResponse(BaseModel):
    package_id: int
    logistics_no: str
    no_source: str
    match_status: str
    staging_location: Optional[str] = None
    arrival_status: str = "normal"
    company: Optional[str] = None
    remark: Optional[str] = None
    matched_orders: List[Dict[str, Any]] = []
    order_progress: List[Dict[str, Any]] = Field(default_factory=list)
    goods_progress: List[Dict[str, Any]] = Field(default_factory=list)
    is_resupply: bool = False
    resolution_id: Optional[int] = None
    duplicate: bool = False
    duplicate_info: Optional[Dict[str, Any]] = None
    parent_logistics_no: Optional[str] = None
    registration_cancelled: bool = False
    registration_cancelled_at: Optional[str] = None
    verified_logistics_numbers: List[str] = Field(default_factory=list)


class ParentRelationRequest(BaseModel):
    """已收但尚未开始质检的箱，显式补核验母单关系。"""

    parent_logistics_no: str = Field(min_length=1, max_length=128)
    parent_confirmed: bool = False
    parent_confirmation_note: Optional[str] = Field(default=None, max_length=500)
    label_photo_url: Optional[str] = None
