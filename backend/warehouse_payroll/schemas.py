from datetime import date
from uuid import UUID

from pydantic import BaseModel, field_validator


class ReportInput(BaseModel):
    week_start: date
    request_id: UUID

    @field_validator("week_start")
    @classmethod
    def must_be_monday(cls, value):
        if value.weekday() != 0:
            raise ValueError("周开始日期必须为周一")
        return value
