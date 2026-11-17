"""组装短缺补报：缺件为实际新增差额，不从整单采购量相减。"""
from typing import Annotated, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

PositiveInt = Annotated[int, Field(gt=0, strict=True, le=2147483647)]


class AssemblyExceptionRequest(BaseModel):
    request_id: UUID
    inspection_round: PositiveInt
    assembly_round_id: Optional[PositiveInt] = None
    child_sku: str = Field(min_length=1, max_length=255)
    order_sn: str = Field(min_length=1, max_length=80)
    item_id: PositiveInt
    missing_quantity: PositiveInt
    affected_sets: Optional[PositiveInt] = None
    owner_user_id: PositiveInt
    owner_role: Literal["qc", "ops", "purchase"] = "qc"
    photos: List[str] = Field(default_factory=list, max_length=10)
    exception_detail: Optional[str] = Field(None, max_length=2000)
    confirmed_additional: bool = False
    known_report_ids: List[PositiveInt] = Field(default_factory=list, max_length=100)
    known_legacy_exception_ids: List[PositiveInt] = Field(default_factory=list, max_length=100)
