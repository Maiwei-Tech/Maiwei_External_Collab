"""Counts remain optional. A source confirmation is a fact, not ERP verification."""
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ResupplyWorkAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=0)
    decision_token: str = Field(min_length=64, max_length=64)
    action: Literal["link", "unlink", "finish", "reopen"]
    qc_item_id: Optional[int] = Field(None, gt=0, strict=True)
    shipment_id: Optional[int] = Field(None, gt=0, strict=True)
    link_id: Optional[int] = Field(None, gt=0, strict=True)
    confirmed: bool = False

    @model_validator(mode="after")
    def scope(self):
        if self.action == "link":
            if self.qc_item_id is None or not self.confirmed or self.link_id is not None:
                raise ValueError("请核对本批实物确属这条补发，再保存关联")
        elif self.action == "unlink":
            if self.link_id is None or self.qc_item_id is not None or self.shipment_id is not None:
                raise ValueError("请选择需要撤销的原补发关联")
        elif self.qc_item_id is not None or self.link_id is not None or self.shipment_id is not None or not self.confirmed:
            raise ValueError("请明确确认本条补发的实际处理情况")
        return self


class ResupplyMaterialAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=0)
    action: Literal["save", "remove", "restore", "record_quantity"]
    sku: Optional[str] = Field(None, min_length=1, max_length=255)
    mode: Optional[Literal["qualified_unstocked", "lingxing_stock"]] = None
    source_item_id: Optional[int] = Field(None, gt=0, strict=True)
    quantity: Optional[int] = Field(None, gt=0, strict=True)
    material_id: Optional[int] = Field(None, gt=0, strict=True)
    confirmed: bool = False

    @model_validator(mode="after")
    def scope(self):
        if self.action == "save":
            if not self.confirmed or not self.sku or self.mode is None or self.material_id is not None:
                raise ValueError("请核对原料已合格、尚未用掉，并选择真实来源")
            if (self.mode == "qualified_unstocked") != (self.source_item_id is not None):
                raise ValueError("原合格余料请选择原质检记录；领星库存件无需冒充新来货")
        elif self.action == "record_quantity":
            if self.material_id is None or any(v is not None for v in (self.sku, self.mode, self.source_item_id)):
                raise ValueError("补记使用数量请选择原配套记录")
        elif self.material_id is None or any(v is not None for v in (
                self.sku, self.mode, self.source_item_id, self.quantity)):
            raise ValueError("请选择需要更正撤销的原配套来源")
        return self
