from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator, model_serializer, model_validator


class RestockTarget(BaseModel):
    model_config = {"extra": "forbid"}
    sid: str = Field(min_length=1, max_length=80)
    asin: str = Field(min_length=1, max_length=16)
    seller_sku: str = Field(min_length=1, max_length=128)
    local_sku: str = Field(min_length=1, max_length=120)
    manual_fnsku: str = Field(default="", max_length=80, pattern=r"^[A-Za-z0-9]*$")

    @field_validator("manual_fnsku", mode="before")
    @classmethod
    def trim_manual_fnsku(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("sid", "asin", "seller_sku", "local_sku")
    @classmethod
    def nonblank(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("商品身份不能为空")
        return value


class RestockCandidateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    operator: str = Field(default="", max_length=120)
    planning_mode: Literal["suggestion", "manual"] = "suggestion"
    prefill_suggestions: bool = False
    targets: list[RestockTarget] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def manual_fnsku_requires_manual_plan(self):
        if self.planning_mode != "manual" and any(target.manual_fnsku for target in self.targets):
            raise ValueError("手填FNSKU仅用于自主发货计划")
        return self


class RestockSelection(BaseModel):
    model_config = {"extra": "forbid"}
    key: str = Field(min_length=1, max_length=500)
    sku: str | None = Field(default=None, max_length=120)
    quantity: StrictInt = Field(gt=0, le=1000000)
    product_group: str = Field(min_length=1, max_length=120)
    channel: str = Field(default="", max_length=200)
    snapshot_id: StrictInt | None = Field(default=None, gt=0)
    snapshot_generated_at: str | None = Field(default=None, min_length=1, max_length=80)
    allocation_version: Literal["signed-ready-v1"] | None = None
    deviation_reason: str = Field(default="", max_length=180)
    transfer_source_sid: str = Field(default="", max_length=80, pattern=r"^[0-9]*$")
    transfer_quantity: StrictInt = Field(default=0, ge=0, le=1000000)
    manual_stock: StrictBool = False

    @model_validator(mode="after")
    def complete_transfer(self):
        if bool(self.transfer_source_sid) != bool(self.transfer_quantity) or self.transfer_quantity > self.quantity:
            raise ValueError("调出店铺与调拨数量须一起填写，且不能超过本行发货量")
        return self

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        fields = handler(self)
        if self.sku is None:
            fields.pop("sku", None)
        if not self.transfer_source_sid:
            fields.pop("transfer_source_sid", None)
            fields.pop("transfer_quantity", None)
        if not self.manual_stock:
            fields.pop("manual_stock", None)
        return fields


class RestockPlanRequest(RestockCandidateRequest):
    layout_version: Literal["operator-summary-v1"] | None = None
    record_key: UUID | None = None
    channel: str = Field(default="", max_length=200)
    product_attribute: str = Field(default="", max_length=80)
    plan_date: date
    selections: list[RestockSelection] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def suggestion_requires_snapshot(self):
        if self.planning_mode == "suggestion" and any(
                selection.snapshot_id is None or selection.snapshot_generated_at is None
                or selection.allocation_version is None for selection in self.selections):
            raise ValueError("按建议发货须提供建议快照与分配版本")
        return self
