from datetime import date
from typing import List, Literal
from uuid import UUID
from pydantic import BaseModel, Field, field_validator, model_serializer


class CandidateRequest(BaseModel):
    operator: str = Field(default="", max_length=120)
    shop_sid: str = Field(default="", max_length=80)
    source: Literal["new", "signed", "available"] = "new"
    skus: List[str] = Field(default_factory=list, max_length=500)

    @field_validator("skus")
    @classmethod
    def normalize_skus(cls, values):
        values = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        if any(len(value) > 120 for value in values):
            raise ValueError("SKU长度不能超过120个字符")
        return values


class Selection(BaseModel):
    key: str = Field(max_length=500)
    quantity: int = Field(gt=0, le=1000000)
    product_group: str = Field(min_length=1, max_length=120)
    channel: str = Field(default="", max_length=200)
    sku: str | None = Field(default=None, max_length=120)

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        fields = handler(self)
        if self.sku is None:
            fields.pop("sku", None)  
        return fields


class PlanRequest(CandidateRequest):
    record_key: UUID | None = None
    preview_only: bool = False
    channel: str = Field(default="", max_length=200)
    product_attribute: str = Field(default="", max_length=80)
    plan_date: date
    selections: List[Selection] = Field(min_length=1, max_length=2000)
