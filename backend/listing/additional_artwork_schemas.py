from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Create(Input):
    requestKey: UUID
    skus: list[str] = Field(min_length=1, max_length=50)
    businessLine: Literal["puhuo", "jingpu"]
    deliverableType: Literal["standard", "aplus", "premium_aplus"]
    imageLanguage: str = Field(default="en", max_length=32)
    note: str = Field(default="", max_length=2000)
    originalDesignerName: str = Field(default="", max_length=160)


class Versioned(Input):
    expectedVersion: int = Field(ge=1, strict=True)


class OriginalDesigner(Versioned):
    originalDesignerName: str = Field(min_length=1, max_length=160)


class Assign(Versioned):
    designerUid: int = Field(gt=0, strict=True)
    requiredSets: float = Field(ge=0, le=99, allow_inf_nan=False, strict=True)


class Review(Versioned):
    decision: Literal["approve", "reject"]
    finalSets: float | None = Field(default=None, ge=0, le=99, allow_inf_nan=False, strict=True)
    setsUnit: Literal["performance"] | None = None
    reason: str = Field(default="", max_length=2000)


class ImageReview(Versioned):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=2000)


class AdjustSets(Versioned):
    finalSets: float = Field(ge=0, le=99, allow_inf_nan=False, strict=True)
    setsUnit: Literal["performance"]
    reason: str = Field(min_length=1, max_length=2000)


class Reopen(Versioned):
    reason: str = Field(min_length=1, max_length=2000)


class Cancel(Versioned):
    reason: str = Field(default="", max_length=2000)
