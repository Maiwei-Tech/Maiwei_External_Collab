from datetime import date
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanItemInput(InputModel):
    employee_id: StrictInt = Field(gt=0)
    work_date: date
    target_count: StrictInt | None = Field(default=None, ge=0, le=10000)
    note: str = Field(default="", max_length=300)


class PlanInput(InputModel):
    week_start: date
    title: str = Field(min_length=1, max_length=120)
    items: list[PlanItemInput] = Field(min_length=1, max_length=1400)

    @field_validator("week_start")
    @classmethod
    def monday(cls, value):
        if value.weekday() != 0:
            raise ValueError("周开始日期必须为周一")
        return value

    @field_validator("title")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请输入计划名称")
        return value.strip()


class PlanUpdate(PlanInput):
    expected_version: StrictInt = Field(gt=0)


class VersionInput(InputModel):
    expected_version: StrictInt = Field(gt=0)


class PublishInput(VersionInput):
    preview_token: str = Field(min_length=64, max_length=64)


class ReviseInput(VersionInput):
    reason: str = Field(min_length=2, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_required(cls, value):
        if len(value.strip()) < 2:
            raise ValueError("请填写调整原因")
        return value.strip()
