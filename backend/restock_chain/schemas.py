from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


class Offer(BaseModel):
    sid: str = Field(min_length=1, max_length=32)
    asin: str = Field(min_length=1, max_length=32)
    seller_sku: str = Field(min_length=1, max_length=128)


class SummaryRequest(BaseModel):
    offers: List[Offer] = Field(max_length=200)


class PurchaseCycleBody(BaseModel):
    sku: str = Field(min_length=1, max_length=128)
    days: Optional[int] = Field(default=None, ge=1, le=120)
    adopt: bool = False

    @model_validator(mode="after")
    def one_action(self):
        if self.adopt and self.days is not None:
            raise ValueError("采纳建议和手填天数只能选一个")
        return self


class EventOverrideBody(Offer):
    event_id: int
    join: Optional[bool] = None
    reason: str = Field(default="", max_length=255)

    @model_validator(mode="after")
    def reason_required(self):
        if self.join is not None and not self.reason.strip():
            raise ValueError("纠正节日需要写一句原因")
        return self
