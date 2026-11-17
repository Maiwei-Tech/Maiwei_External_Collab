"""Dedicated logistics actions: purchase decisions and quantities are not writable here."""
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class ResupplyLogisticsAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: StrictInt = Field(ge=0)
    action: Literal["create", "correct", "cancel", "restore"]
    shipment_id: Optional[StrictInt] = Field(None, gt=0)
    tracking_no: Optional[str] = Field(None, max_length=512)
    note: Optional[str] = Field(None, max_length=4000)
    quantity: Optional[StrictInt] = Field(None, gt=0, le=2147483647)

    @model_validator(mode="after")
    def validate_action(self):
        values = {"tracking_no", "note", "quantity"}
        supplied = self.model_fields_set & values
        if self.action == "create" and self.shipment_id is not None:
            raise ValueError("新增物流不带原行号")
        if self.action != "create" and self.shipment_id is None:
            raise ValueError("请选择原物流记录")
        if self.action == "correct" and supplied != values:
            raise ValueError("更正须提交完整物流资料；未知可留空")
        if self.action in ("cancel", "restore") and supplied:
            raise ValueError("取消或恢复只操作原行，不同时更改物流内容")
        return self
