"""Warehouse responses have their own narrow input, separate from purchase decisions."""
from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WarehouseHandoffAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_decision_revision: int = Field(ge=0)
    expected_revision: int = Field(ge=0)
    action: Literal["receive", "blocked", "result", "assign", "undo", "correct"]
    note: Optional[str] = Field(None, max_length=2000)
    result_scope: Optional[Literal["partial", "all_remaining"]] = None
    quantity: Optional[int] = Field(None, gt=0, strict=True)
    source: Literal["warehouse", "lingxing_manual"] = "warehouse"
    domain: Literal["warehouse", "return", "resupply"] = "warehouse"
    actual_handler: Optional[str] = Field(None, max_length=120)
    actual_at: Optional[datetime] = None
    assignee_user_id: Optional[int] = Field(None, gt=0, strict=True)
    target_event_id: Optional[int] = Field(None, gt=0, strict=True)

    @model_validator(mode="after")
    def action_fields(self):
        is_result = self.action in ("result", "correct")
        if is_result != (self.result_scope is not None):
            raise ValueError("实际结果必须明确记录部分还是本条剩余已全部处理")
        if self.action == "assign" and self.assignee_user_id is None:
            raise ValueError("接手必须选择质检人员")
        if self.action != "assign" and self.assignee_user_id is not None:
            raise ValueError("本次动作不能更改接手人")
        if (self.action in ("undo", "correct")) != (self.target_event_id is not None):
            raise ValueError("更正或撤销必须选择原记录")
        if not is_result and (self.quantity is not None or self.actual_at is not None
                              or self.actual_handler is not None or self.source != "warehouse"
                              or self.domain != "warehouse"):
            raise ValueError("实际办理信息仅用于记录结果")
        if self.source == "warehouse" and self.domain != "warehouse":
            raise ValueError("普通现场回复不能代替退货或补发质检结果")
        if self.actual_at is not None:
            
            if self.actual_at.tzinfo is not None:
                from datetime import timedelta, timezone
                self.actual_at = self.actual_at.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        return self
