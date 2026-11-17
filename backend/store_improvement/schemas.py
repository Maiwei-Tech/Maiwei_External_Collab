from datetime import date
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    record_key: UUID | None = None
    revision: int = Field(default=0, ge=0)
    category: Literal["广告", "定价", "产品结构", "支持事项"]
    title: str = Field(min_length=1, max_length=100)
    seller_sku: str = Field(default="", max_length=200)
    owner: str = Field(min_length=1, max_length=100)
    executed_on: date
    review_on: date
    status: Literal["待执行", "观察中", "有效", "无效", "待支持"] = "待执行"
    measure: str = Field(min_length=1, max_length=2000)
    result: str = Field(default="", max_length=2000)
    next_step: str = Field(default="", max_length=2000)

    @field_validator("title", "owner", "measure")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("内容不能为空")
        return value.strip()


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    week: int = Field(ge=1, le=5)
    revision: int = Field(default=0, ge=0)
    conclusion: str = Field(min_length=1, max_length=3000)
    effectiveness: str = Field(min_length=1, max_length=3000)
    next_step: str = Field(min_length=1, max_length=3000)

    @field_validator("conclusion", "effectiveness", "next_step")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("内容不能为空")
        return value.strip()
