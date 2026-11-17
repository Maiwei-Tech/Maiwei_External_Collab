"""Registered catalogue purchasing identities, independent of Amazon Offer fields."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, field_validator


class CatalogIdentity(BaseModel):
    source_kind: Literal["catalog"] = "catalog"
    product_id: StrictInt = Field(gt=0)
    local_sku: str = Field(min_length=1, max_length=255)

    @field_validator("local_sku")
    @classmethod
    def nonblank_sku(cls, value):
        if not value.strip():
            raise ValueError("本地SKU不能为空")
        return value.strip()


class CatalogOptions(CatalogIdentity):
    plan_sid: str | None = Field(default=None, max_length=32)


class CatalogOptionsBatch(BaseModel):
    items: list[CatalogOptions] = Field(min_length=1, max_length=100)


class CatalogCheckTarget(CatalogIdentity):
    plan_sid: str = Field(default="", max_length=32)
    exclude_action_id: str | None = Field(default=None, min_length=1, max_length=36)

    @field_validator("plan_sid")
    @classmethod
    def canonical_sid(cls, value):
        if value and (not value.isdigit() or int(value) <= 0 or str(int(value)) != value):
            raise ValueError("请选择有效目的店铺")
        return value


class CatalogCheck(BaseModel):
    targets: list[CatalogCheckTarget] = Field(min_length=1, max_length=100)


class CatalogPlanItem(CatalogCheckTarget):
    quantity: StrictInt = Field(gt=0, le=1000000)
    wid: StrictInt = Field(gt=0)
    expect_date: date | None = None
    remark: str = Field(default="", max_length=500)
    check_fingerprint: str = Field(min_length=64, max_length=64)
    allow_existing: bool = False


class CatalogPreview(BaseModel):
    items: list[CatalogPlanItem] = Field(min_length=1, max_length=100)
    remark: str = Field(default="", max_length=500)
