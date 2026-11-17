from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

Country = Literal["AU", "UK", "FR", "DE"]
EventKind = Literal["holiday", "promotion", "season"]
DateStatus = Literal["confirmed", "reference", "pending"]
COUNTRIES = ("AU", "UK", "FR", "DE")


class EventWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    country: Country
    year: int = Field(ge=1, le=9999)
    title: str = Field(min_length=1, max_length=120)
    kind: EventKind
    date_status: DateStatus
    start_date: date | None = None
    end_date: date | None = None
    timing_note: str = Field(default="", max_length=240)
    description: str = Field(default="", max_length=2000)
    product_tags: str = Field(default="", max_length=400)
    source_url: HttpUrl | None = Field(default=None, max_length=2000)
    reviewed_on: date | None = None

    @field_validator("source_url", mode="before")
    @classmethod
    def empty_source(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def check_dates(self):
        if self.date_status == "pending":
            if self.start_date or self.end_date:
                raise ValueError("待公布的活动不能填写确定日期")
        elif not self.start_date:
            raise ValueError("请填写开始日期；尚无日期时请选择待公布")
        if self.start_date:
            self.end_date = self.end_date or self.start_date
            if self.start_date.year != self.year:
                raise ValueError("所属年份应与开始日期一致")
            if self.end_date < self.start_date:
                raise ValueError("结束日期不能早于开始日期")
            if (self.end_date - self.start_date).days > 365:
                raise ValueError("单条事件不能超过366天")
        return self

    def database_values(self):
        values = self.model_dump()
        values["source_url"] = str(self.source_url) if self.source_url else None
        return values


class EventUpdate(EventWrite):
    version: int = Field(ge=1)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    country: Country
    year: int
    title: str
    kind: EventKind
    date_status: DateStatus
    start_date: date | None
    end_date: date | None
    timing_note: str
    description: str
    product_tags: str
    source_url: str | None
    reviewed_on: date | None
    version: int
    updated_by_name: str | None
    updated_at: datetime


class EventList(BaseModel):
    countries: list[Country]
    events: list[EventOut]
    can_manage: bool
