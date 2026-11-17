"""数量均按采购明细的采购单位，0与未记录分开；不能强制点数。"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class QuantityRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qc_item_id: int = Field(gt=0)
    received_quantity: int | None = Field(default=None, ge=0, strict=True)
    checked_quantity: int | None = Field(default=None, ge=0, strict=True)
    arrival_revision: int | None = Field(default=None, ge=1, strict=True)
    arrival_judgement: Literal["unknown", "likely_complete", "incomplete"] | None = None
    judgement_revision: int | None = Field(default=None, ge=0, strict=True)


class QuantityBatchSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    rows: list[QuantityRow] = Field(default_factory=list)
    partial: bool = False
    checked_scope: Literal["done", "remaining"] | None = None
    expected_revision: int | None = Field(default=None, ge=0, strict=True)


class QuantitySubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity_batch: QuantityBatchSubmit | None = None


class PurchaseArrivalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_sn: str = Field(min_length=1, max_length=80)
    item_id: int = Field(gt=0, strict=True)
    received_quantity: int | None = Field(default=None, ge=0, strict=True)


class QuantityContinueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    kind: Literal["remaining", "arrival", "recheck"]
    source_item_ids: list[int] | None = None
    rows: list[QuantityRow] = Field(default_factory=list)
    purchase_items: list[PurchaseArrivalItem] | None = None
    package_id: int | None = Field(default=None, gt=0, strict=True)


class QuantitySaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=0, strict=True)
    rows: list[QuantityRow] = Field(default_factory=list)
    checked_scope: Literal["done", "remaining"] | None = None
    draft: dict | None = None
    intent: Literal["save", "start", "later", "precheck"] = "save"


class QuantityCorrectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=0, strict=True)
    rows: list[QuantityRow] = Field(default_factory=list)
    checked_scope: Literal["done", "remaining"] | None = None


class QuantityRecoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=0, strict=True)
    action: Literal["restore_remaining", "finish_remaining", "void_arrival", "restore_arrival",
                    "restore_exception", "mark_erp_handled", "undo_erp_handled"]
    qc_item_ids: list[int] | None = None


class PackageGoodsRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    arrival_id: int | None = Field(default=None, gt=0, strict=True)
    arrival_revision: int | None = Field(default=None, ge=1, strict=True)
    product_name: str | None = Field(default=None, max_length=500)
    unit_label: str | None = Field(default=None, max_length=40)
    received_quantity: int | None = Field(default=None, ge=0, strict=True)
    is_void: bool | None = Field(default=None, strict=True)


class PackageGoodsSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    rows: list[PackageGoodsRow] = Field(min_length=1)


class PackageGoodsAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    arrival_revision: int = Field(ge=1, strict=True)
    qc_item_id: int = Field(gt=0, strict=True)
    confirm_purchase_unit: bool = False
