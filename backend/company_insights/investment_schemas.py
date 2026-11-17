from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


Category = Literal["purchase", "freight", "advertising", "store", "unknown"]


class Allocation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sid: str = Field(min_length=1, max_length=30)
    sku: str = Field(default="", max_length=160)
    amount: Decimal = Field(max_digits=18, decimal_places=4, allow_inf_nan=False)
    basis: str = Field(default="直接归属", max_length=120)


class InvestmentReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expectedVersion: int = Field(ge=1, strict=True)
    state: Literal["pending", "confirmed", "funding", "excluded", "linked"]
    category: Category
    currency: str = Field(default="", max_length=8, pattern=r"^(?:[A-Z]{3,8})?$")
    occurredOn: date
    allocations: list[Allocation] = Field(default_factory=list, max_length=50)
    linkedTo: str | None = Field(default=None, max_length=36)
    paymentState: Literal["unverified", "paid"] = "unverified"
    paymentReference: str = Field(default="", max_length=160)
    independentExpenseConfirmed: bool = False
    note: str = Field(default="", max_length=500)


class InvestmentManual(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    requestKey: UUID
    reference: str = Field(min_length=1, max_length=160)
    amount: Decimal = Field(max_digits=18, decimal_places=4, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3,8}$")
    occurredOn: date
