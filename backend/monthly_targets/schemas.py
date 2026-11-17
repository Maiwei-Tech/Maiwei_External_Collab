from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Amount = Decimal


class Proposal(BaseModel):
    user_id: int
    site: str = Field(pattern="^(UK|AU|DE|FR)$")
    version: int = Field(ge=0)
    profit: Amount = Field(ge=-100000000, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)
    measures: str = Field(min_length=1, max_length=2000)
    submit: bool = False


class ReviewItem(BaseModel):
    id: int
    version: int = Field(ge=1)
    profit: Amount = Field(ge=-100000000, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)


class Review(BaseModel):
    action: Literal["review", "return", "publish"]
    items: list[ReviewItem] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class SettingsUpdate(BaseModel):
    version: int = Field(ge=0)
    reviewer_ids: list[int] = Field(min_length=1, max_length=10)


class TargetConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target_id: int = Field(gt=0)
    publication_id: int = Field(gt=0)
    feedback_version: int = Field(default=0, ge=0)
    feedback: str = Field(min_length=1, max_length=2000)

    @field_validator('feedback')
    @classmethod
    def meaningful_feedback(cls, value):
        value = value.strip()
        if not value:
            raise ValueError('请填写目标反馈内容')
        return value


class ImportBatch(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class ReviewImportSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file: str = Field(min_length=1, max_length=500)
    sheet: str = Field(min_length=1, max_length=100)
    row: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')

    @field_validator('file')
    @classmethod
    def filename_only(cls, value):
        if not value.strip() or any(char in value for char in ('/', '\\', ':')):
            raise ValueError('来源只记录文件名，不能包含本机路径')
        return value


class ReviewImportItem(ReviewItem):
    model_config = ConfigDict(extra='forbid')
    id: int = Field(gt=0)
    source: ReviewImportSource


class ReviewImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reviewer_id: int = Field(gt=0)
    items: list[ReviewImportItem] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class RewardRules(BaseModel):
    version: int = Field(ge=0)
    sites: list[Literal["UK", "AU", "DE", "FR"]] = Field(min_length=1, max_length=4)
    attainment: int = Field(default=200, ge=0, le=10000)
    team: int = Field(default=300, ge=0, le=10000)
    first: int = Field(default=300, ge=0, le=10000)
    second: int = Field(default=200, ge=0, le=10000)
    third: int = Field(default=100, ge=0, le=10000)


class Settlement(BaseModel):
    version: int = Field(ge=1)
    preview_token: str = Field(pattern="^[a-f0-9]{64}$")
    costs_checked: bool
    refunds_checked: bool
    logistics_checked: bool
    packing_checked: bool
    note: str = Field(min_length=1, max_length=1000)


class PerformanceSync(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: int | None = Field(default=None, gt=0)
    leader: str | None = Field(default=None, max_length=100)


class TargetProfitSync(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: int = Field(gt=0)


class PerformanceRules(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=0)
    min_profit: Decimal = Field(ge=0, le=100000000, decimal_places=2, allow_inf_nan=False)
    turnover_days: Decimal = Field(gt=0, le=10000, decimal_places=2, allow_inf_nan=False)
    tolerance_percent: Decimal = Field(ge=0, le=100, decimal_places=2, allow_inf_nan=False)
    reward: Decimal = Field(ge=0, le=100000, decimal_places=2, allow_inf_nan=False)
    suspension_approver_id: int | None = Field(default=None, gt=0)


class PerformanceSuspension(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: int = Field(gt=0)
    sid: str = Field(pattern=r'^[0-9]{1,20}$')
    version: int = Field(ge=0)
    dates: list[date] = Field(max_length=31)
    reason: str = Field(min_length=1, max_length=1000)


class PerformanceAwardDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: int = Field(gt=0)
    version: int = Field(ge=0)
    evidence_token: str = Field(pattern=r'^[a-f0-9]{64}$')
    approve: bool
    reason: str = Field(min_length=1, max_length=1000)
