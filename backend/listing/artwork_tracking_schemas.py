from datetime import date
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TrackingFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sample: Literal["unknown", "yes", "no"] = "unknown"
    contact: str = Field("", max_length=160)
    team: str = Field("", max_length=160)
    dueDate: date | None = None
    requirementUrl: str = Field("", max_length=2000)
    teamUrl: str = Field("", max_length=2000)
    note: str = Field("", max_length=5000)

    @field_validator("requirementUrl", "teamUrl")
    @classmethod
    def safe_url(cls, value):
        if value:
            try:
                url = urlsplit(value)
                if (url.scheme not in {"http", "https"} or not url.hostname or url.username
                        or url.password or any(c.isspace() or c in '<>"\'\\' for c in value)):
                    raise ValueError()
                _ = url.port
            except ValueError:
                raise ValueError("链接须为有效的 HTTP 或 HTTPS 地址") from None
        return value


class UpdateTracking(TrackingFields):
    expectedVersion: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=500)


class CompletionFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    completionDate: date | None = None

    @field_validator("completionDate")
    @classmethod
    def actual_completion(cls, value):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        if value and value > datetime.now(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("完成日期不能晚于今天；预计日期请填写计划完成日期")
        return value


class TrackingRecordFields(TrackingFields, CompletionFields):
    pass


class UpdateCompletion(CompletionFields):
    completionDate: date | None
    expectedVersion: int = Field(ge=0)


class HistoryFields(TrackingFields):
    skus: list[str] = Field(min_length=1, max_length=50)
    productName: str = Field(min_length=1, max_length=500)
    developer: str = Field("", max_length=160)
    designer: str = Field(min_length=1, max_length=160)
    imageLanguage: str = Field("", max_length=32)
    deliverableType: Literal["standard", "aplus", "premium_aplus"]
    completedDate: date
    completedSets: Decimal | None = Field(None, gt=0, le=999, allow_inf_nan=False)
    sourceReference: str = Field(min_length=1, max_length=500)
    archived: bool = False

    @field_validator("skus")
    @classmethod
    def valid_skus(cls, values):
        from listing.constants import biz_line_of
        values = [value.strip() for value in values]
        if any(not value or len(value) > 160 or any(c.isspace() for c in value) for value in values):
            raise ValueError("SKU 不能为空、包含空白或超过 160 字")
        if len({value.casefold() for value in values}) != len(values):
            raise ValueError("同组 SKU 不能重复")
        if any(biz_line_of(value) != "jingpu" for value in values):
            raise ValueError("这里只能补登记精铺 SKU")
        return values

    @field_validator("completedSets")
    @classmethod
    def quarter_sets(cls, value):
        if value is not None and value % Decimal("0.25"):
            raise ValueError("图片套数须为 0.25 的倍数；未知请留空")
        return value

    @model_validator(mode="after")
    def past_completion(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        if self.completedDate > datetime.now(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("历史完成日期不能晚于今天")
        return self


class SaveHistory(HistoryFields):
    requestKey: UUID
    expectedVersion: int = Field(0, ge=0)
    reason: str = Field(min_length=1, max_length=500)
