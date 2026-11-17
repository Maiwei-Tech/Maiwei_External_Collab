from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .schemas import PlanRequest


class SourceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["warehouse", "signed", "pending"]
    order_sn: str = Field(default="", max_length=120)
    item_id: str = Field(default="", max_length=120)
    quantity: int = Field(strict=True, ge=0, le=1000000)


class ItemSources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=500)
    sources: list[SourceChoice] = Field(min_length=1, max_length=100)


class BatchCreate(PlanRequest):
    request_key: str
    name: str = Field(min_length=1, max_length=100)
    items: list[ItemSources] = Field(min_length=1, max_length=500)

    @field_validator("request_key")
    @classmethod
    def valid_request_key(cls, value):
        return str(UUID(value))

    @field_validator("name")
    @classmethod
    def trim_name(cls, value):
        if not value.strip():
            raise ValueError("请输入批次名称")
        return value.strip()


class EvidenceRequest(BaseModel):
    days: int = Field(default=90, strict=True, ge=1, le=365)


class LinkAllocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=500)
    quantity: int = Field(strict=True, gt=0, le=1000000)


class LinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, gt=0)
    source_line_id: str = Field(min_length=1, max_length=120)
    allocations: list[LinkAllocation] = Field(min_length=1, max_length=2000)


class LinkDates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, gt=0)
    dispatch_date: date | None = None
    arrived_date: date | None = None
    eta_days: int | None = Field(default=None, strict=True, ge=1, le=365)
    note: str = Field(default="", max_length=1000)


class LinkDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, gt=0)
