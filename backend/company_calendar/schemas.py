from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

DayType = Literal["workday", "rest", "holiday", "makeup"]

MAX_WRITE_SPAN_DAYS = 366


class CalendarDayOut(BaseModel):
    day: date
    day_type: DayType
    note: Optional[str] = None
    updated_by_name: Optional[str] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class CalendarRangeUpdate(BaseModel):
    start: date
    end: date
    day_type: DayType
    note: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _check_range(self):
        if self.start > self.end:
            raise ValueError("start 不能晚于 end")
        if (self.end - self.start).days + 1 > MAX_WRITE_SPAN_DAYS:
            raise ValueError(f"一次最多设置 {MAX_WRITE_SPAN_DAYS} 天")
        return self
