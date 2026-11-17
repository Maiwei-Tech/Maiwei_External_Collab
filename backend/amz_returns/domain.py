"""Validated inputs and auditable, row-linked AI outputs for FBA returns."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal[
    "质量问题",
    "尺寸不符",
    "描述差异",
    "仓储或物流破损",
    "买家主观原因",
    "适配或用途不符",
    "配送时效",
    "无法投递或拒收",
    "缺件或错发",
    "原因不明",
]

REASONS = {
    "QUALITY_UNACCEPTABLE": ("质量不满意", "质量问题"),
    "DEFECTIVE": ("商品有缺陷", "质量问题"),
    "APPAREL_TOO_LARGE": ("尺寸偏大", "尺寸不符"),
    "APPAREL_TOO_SMALL": ("尺寸偏小", "尺寸不符"),
    "APPAREL_STYLE": ("不喜欢款式", "买家主观原因"),
    "NOT_AS_DESCRIBED": ("与描述不符", "描述差异"),
    "DAMAGED_BY_FC": ("选择仓库损坏，责任待核实", "仓储或物流破损"),
    "DAMAGED_BY_CARRIER": ("选择运输损坏，责任待核实", "仓储或物流破损"),
    "UNWANTED_ITEM": ("不再需要", "买家主观原因"),
    "ORDERED_WRONG_ITEM": ("买错商品", "买家主观原因"),
    "MISORDERED": ("下单相关选项，具体情况待核实", "买家主观原因"),
    "NOT_COMPATIBLE": ("不适用或不兼容", "适配或用途不符"),
    "MISSED_ESTIMATED_DELIVERY": ("未按预计时间送达", "配送时效"),
    "UNDELIVERABLE_UNKNOWN": ("无法投递，具体原因不明", "无法投递或拒收"),
    "UNDELIVERABLE_REFUSED": ("无法投递或拒收，具体情况待核实", "无法投递或拒收"),
    "MISSING_PARTS": ("缺少部件", "缺件或错发"),
    "WRONG_ITEM": ("收到错误商品", "缺件或错发"),
    "SWITCHEROO": ("商品不符类选项，不能据此认定买家欺诈", "原因不明"),
    "UNAUTHORIZED_PURCHASE": ("购买授权异常，待核实", "原因不明"),
    "NO_REASON_GIVEN": ("未提供原因", "原因不明"),
}


class ReturnRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    row_id: int = Field(ge=1)
    asin: str = Field(pattern=r"^[A-Z0-9]{10}$")
    product_name: str = Field(default="", max_length=1000)
    quantity: int = Field(ge=1, le=100_000)
    reason: str = Field(default="NO_REASON_GIVEN", max_length=100)
    customer_comment: str = Field(default="", max_length=5000)
    
    order_id: str = Field(default="", max_length=100)
    disposition: str = Field(default="", max_length=100)

    @field_validator("reason", mode="before")
    @classmethod
    def blank_reason(cls, value):
        return str(value or "").strip() or "NO_REASON_GIVEN"


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    
    rows: list[ReturnRecord] = Field(min_length=1, max_length=50)

    @field_validator("rows")
    @classmethod
    def unique_rows(cls, rows):
        if len({r.row_id for r in rows}) != len(rows):
            raise ValueError("原始记录行号不能重复")
        return rows


class ModelRow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    row_id: int
    product_name_cn: str = Field(min_length=1, max_length=80)
    comment_cn: str = Field(min_length=1, max_length=600)
    primary_category: Category
    secondary_tags: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        max_length=5
    )
    evidence_source: Literal["买家留言", "退货原因选项", "无明确证据"]
    evidence_quote: str = Field(max_length=1000)
    suggestion: str = Field(min_length=1, max_length=300)

    @field_validator("product_name_cn", "comment_cn", "suggestion")
    @classmethod
    def require_chinese(cls, value: str) -> str:
        if not re.search(r"[\u4e00-\u9fff]", value):
            raise ValueError("分析内容需要使用中文")
        return value

    @field_validator("product_name_cn")
    @classmethod
    def plain_product_name(cls, value: str) -> str:
        
        
        return re.sub(r"[<>\[\]`*_@\\]", "", value).replace("\n", " ")


class ModelBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rows: list[ModelRow] = Field(min_length=1, max_length=10)
