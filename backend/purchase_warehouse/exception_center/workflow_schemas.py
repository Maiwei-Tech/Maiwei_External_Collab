"""采购确认处理范围；仓库核对整轮实物，不代改采购意见。"""
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from purchase_warehouse.qc.schemas import QcSaveRequest
from .schemas import ResolutionSource


class ScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    qc_item_id: int = Field(gt=0, strict=True)
    additional_quantity: int = Field(ge=0, strict=True)
    expected_event_id: int | None = Field(None, gt=0, strict=True)


class OpinionScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    allocations: list[ResolutionSource] = Field(min_length=1)
    expected_event_id: int | None = Field(None, gt=0, strict=True)
    expected_decision_revision: int = Field(ge=0, strict=True)


class RoundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_version: str = Field(min_length=64, max_length=64)
    confirmed_all_goods: bool = Field(strict=True)
    evidence_version: str | None = Field(None, min_length=64, max_length=64)
    draft: QcSaveRequest | None = None
