"""See the collaboration README for environment and data scope."""
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ExceptionCreateRequest(BaseModel):
    source_type: Literal["qc", "assembly", "stock_in"]
    source_ref: Optional[int] = None
    sku: Optional[str] = None
    product_name: Optional[str] = None
    order_sn: Optional[str] = None
    item_id: Optional[int] = None
    quantity_exception: int = Field(gt=0)
    exception_type: Optional[str] = None
    exception_detail: Optional[str] = None
    photos: List[str] = []
    
    
    owner_role: Optional[Literal["ops", "purchase", "qc"]] = None
    owner_user_id: Optional[int] = None
    owner_name: Optional[str] = None


class ResolutionSource(BaseModel):
    qc_item_id: int = Field(gt=0, strict=True)
    quantity: int = Field(gt=0, strict=True)


class ResolutionCreateRequest(BaseModel):
    request_id: Optional[UUID] = None
    source_allocations: List[ResolutionSource] = Field(default_factory=list)
    quantity: int
    return_decision: bool = False
    resupply_decision: bool = False
    goods_disposition: Optional[
        Literal["退回供应商", "让步接收入库", "报废", "留仓待定"]
    ] = None
    return_tracking_no: Optional[str] = None
    resupply_tracking_no: Optional[str] = None
    refund_amount: Optional[Decimal] = None
    deduction_amount: Optional[Decimal] = None
    
    return_method: Optional[Literal["自寄", "上门取件"]] = None
    pickup_code: Optional[str] = Field(None, max_length=64)
    return_ship_to: Optional[str] = None
    warehouse_instruction: Optional[str] = Field(None, max_length=2000)


class ResolutionUpdateRequest(ResolutionCreateRequest):
    quantity: Optional[int] = None       
    return_done: Optional[bool] = None
    resupply_done: Optional[bool] = None
    expected_decision_revision: Optional[int] = Field(None, ge=0)
    expected_revision: Optional[int] = Field(None, ge=0)


class ExceptionReviewRequest(BaseModel):
    action: Literal["approve", "reject"]
    reason: Optional[str] = None


class ReturnDoneRequest(BaseModel):
    """退货任务手机处理页提交:自寄带运单号(+可选截图),上门取件两者都可不带。"""
    tracking_no: Optional[str] = None
    receipts: Optional[List[str]] = None
    expected_decision_revision: Optional[int] = Field(None, ge=1)
