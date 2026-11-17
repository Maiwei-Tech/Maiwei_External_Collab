"""库存查询与计划编辑输入；店铺范围由路由重新授权。"""
from __future__ import annotations

import re
from typing import Annotated, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

MAX_LINES = 300
StoreId = Annotated[int, Field(strict=True, gt=0)]
WarehouseId = Annotated[int, Field(strict=True, gt=0)]


class WarehouseScope(BaseModel):
    warehouse: str = Field(default="auto", max_length=16)
    warehouse_ids: List[WarehouseId] = Field(default_factory=list, max_length=100)
    include_purchase_plans: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def one_warehouse_format(self):
        if self.warehouse_ids and self.warehouse.strip() not in ("", "auto"):
            raise ValueError("单仓与多仓不能同时指定")
        return self


class QueryLine(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    qty: Optional[int] = Field(default=None, strict=True, ge=0, le=10_000_000)


class QueryRequest(WarehouseScope):
    store: str = Field(default="", max_length=32)  
    store_ids: List[StoreId] = Field(default_factory=list, max_length=500)
    shipper: str = Field(default="", max_length=80)
    lines: List[QueryLine] = Field(min_length=1, max_length=MAX_LINES)

    @model_validator(mode="after")
    def one_store_format(self):
        if self.store.strip() and self.store_ids:
            raise ValueError("店铺名称与店铺 ID 不能同时指定")
        return self


class StoreQueryRequest(WarehouseScope):
    store_ids: List[StoreId] = Field(min_length=1, max_length=500)
    shipper: str = Field(default="", max_length=80)

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_single_store(cls, value):
        if isinstance(value, dict) and "store_id" in value:
            if "store_ids" in value:
                raise ValueError("请选择单店或多店请求格式")
            value = dict(value)
            value["store_ids"] = [value.pop("store_id")]
        return value


class WeightRequest(BaseModel):
    skus: List[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=100)


class PlanRow(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=1000)
    planned: int = Field(strict=True, ge=0, le=10_000_000)
    msku: str = Field(default="", max_length=256)
    fnsku: str = Field(default="", max_length=256)
    product_type: Literal["普通", "组合"] = "普通"
    processing_reservation_note: str = Field(default="", max_length=4000)

    @field_validator("processing_reservation_note")
    @classmethod
    def safe_reservation_note(cls, value):
        return _validate_export_text(value)


class ExportRequest(BaseModel):
    store_ids: List[StoreId] = Field(default_factory=list, max_length=500)
    export_store_id: Optional[StoreId] = None
    shipper: str = Field(default="", max_length=80)
    items: List[PlanRow] = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def export_store_in_scope(self):
        if self.store_ids and self.export_store_id is not None and self.export_store_id not in self.store_ids:
            raise ValueError("发货店铺必须在本次查询店铺范围内")
        if len(set(self.store_ids)) != 1 and self.export_store_id is None:
            raise ValueError("导出时请选择一个发货店铺")
        return self


ExportQuantity = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-1e15, le=1e15)]
_INVALID_XML_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _validate_export_text(value):
    if isinstance(value, str) and _INVALID_XML_TEXT.search(value):
        raise ValueError("导出文本包含 Excel 不支持的控制字符")
    return value


class QuantityExportRow(BaseModel):
    """用户已查询的结果快照；导出只保留数值，不重新核查库存。"""
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=1000)
    kind: Literal["普通品", "组合品", "组合子件"]
    parent_sku: str = Field(default="", max_length=64)
    per_set: Optional[float] = Field(default=None, strict=True, allow_inf_nan=False, gt=0, le=1e15)
    warehouse: str = Field(default="", max_length=1000)
    stores: str = Field(default="", max_length=16000)
    known: bool = Field(strict=True)
    excluded: bool = Field(default=False, strict=True)
    quantity_review: bool = Field(default=False, strict=True)
    available_signed: Optional[ExportQuantity] = None
    available: Optional[ExportQuantity] = None
    signed_quantity: Optional[ExportQuantity] = None
    transit: Optional[ExportQuantity] = None
    breakdown_note: str = Field(default="", max_length=4000)
    inventory_available_sources: str = Field(default="", max_length=16000)
    inventory_transit_sources: str = Field(default="", max_length=16000)
    locked: Optional[Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0, le=1e15)]] = None
    stock_lock_note: str = Field(default="", max_length=16000)
    purchase_plan_quantity: Optional[Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0, le=1e15)]] = None
    purchase_plan_status: Literal["ready", "review", "unavailable"] = "unavailable"
    purchase_plan_note: str = Field(default="", max_length=4000)

    _safe_text = field_validator("*", mode="before")(_validate_export_text)


class QuantityExportRequest(BaseModel):
    query_scope: str = Field(default="", max_length=16000)
    queried_at: str = Field(default="", max_length=80)
    include_purchase_plans: bool = Field(default=False, strict=True)
    rows: List[QuantityExportRow] = Field(min_length=1, max_length=50_000)

    _safe_text = field_validator("query_scope", "queried_at", mode="before")(_validate_export_text)
