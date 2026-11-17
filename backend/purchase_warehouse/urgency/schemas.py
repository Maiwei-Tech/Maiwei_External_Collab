from typing import List, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OrderSelection(BaseModel):
    order_sn: str = Field(min_length=1, max_length=80)
    whole_order: bool = False
    skus: List[str] = Field(default_factory=list, max_length=200)

    @field_validator("order_sn")
    @classmethod
    def trim_order(cls, value):
        if not value.strip():
            raise ValueError("采购单号不能为空")
        return value.strip()

    @field_validator("skus")
    @classmethod
    def trim_skus(cls, values):
        if any(not s.strip() or len(s.strip()) > 255 for s in values):
            raise ValueError("SKU 不合法")
        return sorted(set(s.strip() for s in values))


class MarkRequest(BaseModel):
    orders: List[OrderSelection] = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=500)
    assignee_id: int | None = Field(None, gt=0)
    request_id: UUID | None = None

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value):
        if not value.strip():
            raise ValueError("请填写加急原因")
        return value.strip()


class StatusRequest(BaseModel):
    package_ids: List[int] = Field(default_factory=list, max_length=100)
    unit_ids: List[int] = Field(default_factory=list, max_length=200)
    order_sns: List[str] = Field(default_factory=list, max_length=100)


class AssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    version: int = Field(ge=0)
    action: Literal["assign", "accept"]
    assignee_id: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def valid_action(self):
        if self.action == "assign" and self.assignee_id is None:
            raise ValueError("请选择新负责人")
        if self.action == "accept" and self.assignee_id is not None:
            raise ValueError("接手人由登录身份确认")
        return self
