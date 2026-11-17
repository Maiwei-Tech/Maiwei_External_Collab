from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

Status = Literal["submitted", "planned", "developing", "acceptance", "done", "returned", "cancelled"]
DIMENSIONS = ("efficiency", "delivery", "process", "teamwork", "communication")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def safe_link(cls, value, info):
        if info.field_name in ("sop_url", "recording_url") and value == "无":
            return ""
        if info.field_name in ("sop_url", "recording_url", "link") and value:
            parsed = urlsplit(value)
            if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
                raise ValueError("链接必须是无账号密码的 HTTP/HTTPS 地址")
        return value


class DemandInput(Input):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=20000)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    cycle: Literal["once", "daily", "weekly", "monthly"] = "once"
    cycle_note: str = Field(default="", max_length=500)
    frequency: float = Field(default=1, gt=0, le=100000, allow_inf_nan=False)
    baseline_hours: float = Field(default=0, ge=0, le=100000, allow_inf_nan=False)
    estimated_hours: float = Field(default=0, ge=0, le=100000, allow_inf_nan=False)
    due_date: date | None = None
    acceptance: str = Field(default="", max_length=10000)
    sop_url: str = Field(default="", max_length=2000)
    recording_url: str = Field(default="", max_length=2000)
    owner_id: int | None = Field(default=None, gt=0)
    requester_id: int | None = Field(default=None, gt=0)
    
    
    baseline_unknown: bool = False

    @model_validator(mode="after")
    def baseline_required(self):
        if self.baseline_hours <= 0 and not self.baseline_unknown:
            raise ValueError("请填写原流程单次耗时（小时）；该需求确实无法量化时勾选「无法量化」")
        return self


class DevelopmentMemberInput(Input):
    user_id: int = Field(gt=0)
    responsibility: str = Field(default="", max_length=2000)


class ScheduleInput(Input):
    user_id: int = Field(gt=0)
    expected_date: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    remaining_hours: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    confirmed: bool = False
    note: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def dates(self):
        if bool(self.start_date) != bool(self.end_date):
            raise ValueError("计划开始和结束日期须同时填写")
        if self.start_date and self.end_date < self.start_date:
            raise ValueError("计划结束不能早于开始")
        if self.confirmed and (self.remaining_hours is None or not self.note):
            raise ValueError("核实排期须填写剩余工时与核实说明")
        if self.confirmed and self.remaining_hours > 0 and not self.start_date:
            raise ValueError("有剩余工时的核实排期须填写起止日期")
        return self


class ScheduleUpdate(ScheduleInput):
    version: int = Field(gt=0)


class CapacityPlanItem(Input):
    demand_id: int = Field(gt=0)
    version: int = Field(gt=0)
    remaining_hours: float = Field(ge=0, le=100000, allow_inf_nan=False)


class CapacityPlanInput(Input):
    start_date: date
    daily_hours: float = Field(default=6, gt=0, le=24, allow_inf_nan=False)
    items: list[CapacityPlanItem] = Field(min_length=1, max_length=50)
    note: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def unique_demands(self):
        ids = [item.demand_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("排期需求不可重复")
        if self.start_date < date.today():
            raise ValueError("排期开始日期不能早于今天")
        return self


class AssignInput(Input):
    schedules: list[ScheduleInput] | None = Field(default=None, max_length=10)
    version: int = Field(ge=1)
    owner_id: int = Field(gt=0)
    due_date: date | None = None
    estimated_hours: float = Field(default=0, ge=0, le=100000, allow_inf_nan=False)
    note: str = Field(default="", max_length=5000)
    development_mode: Literal["single", "multiple"] | None = None
    developers: list[DevelopmentMemberInput] | None = Field(default=None, max_length=10)

    @model_validator(mode="after")
    def check_developers(self):
        if self.development_mode is None:
            if self.developers is not None:
                raise ValueError("请选择开发方式")
            return self
        members = self.developers or []
        ids = [m.user_id for m in members]
        if len(set(ids)) != len(ids):
            raise ValueError("开发人员不可重复")
        if self.development_mode == "multiple":
            if len(ids) < 2 or self.owner_id not in ids:
                raise ValueError("多人开发须包含主负责人及至少一位协作开发人")
            if any(not m.responsibility for m in members):
                raise ValueError("请逐人填写承担的业务内容")
        elif ids and ids != [self.owner_id]:
            raise ValueError("单人开发只能包含指定开发人")
        return self


class DemandUpdate(DemandInput):
    version: int = Field(gt=0)
    progress: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def baseline_required(self):
        
        return self


class RequesterChange(Input):
    version: int = Field(gt=0)
    requester_id: int = Field(gt=0)
    note: str = Field(default="", max_length=2000)


class DeliveryTest(Input):
    scenario: str = Field(min_length=1, max_length=1000)
    steps: str = Field(min_length=1, max_length=3000)
    expected: str = Field(min_length=1, max_length=3000)
    actual: str = Field(min_length=1, max_length=3000)
    result: Literal["passed", "failed"]


class DeliveryEvidence(Input):
    entry_url: str = Field(default="", max_length=2000)
    entry_note: str = Field(default="", max_length=3000)
    screenshot_ids: list[int] = Field(min_length=1, max_length=10)
    tests: list[DeliveryTest] = Field(default_factory=list, max_length=50)

    @field_validator("entry_url")
    @classmethod
    def safe_entry(cls, value):
        if not value:
            return value
        if "\\" in value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("成果入口必须是安全的 HTTP/HTTPS 地址或门户内路径")
        parsed = urlsplit(value)
        if value.startswith("/") and not value.startswith("//") and not parsed.netloc:
            return value
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("成果入口必须是无账号密码的 HTTP/HTTPS 地址或门户内路径")
        return value

    @field_validator("screenshot_ids")
    @classmethod
    def unique_screenshots(cls, value):
        if any(item <= 0 for item in value) or len(set(value)) != len(value):
            raise ValueError("交付截图不可重复且须引用有效附件")
        return value

    @field_validator("tests", mode="before")
    @classmethod
    def compatible_legacy_tests(cls, value):
        
        result = []
        for item in value if isinstance(value, list) else []:
            try:
                result.append(DeliveryTest.model_validate(item))
            except ValidationError:
                continue
        return result


class StoredDeliveryEvidence(DeliveryEvidence):
    """旧版缺截图材料仍可查看，不能用此读取模型通过新的交付或验收。"""
    screenshot_ids: list[int] = Field(default_factory=list, max_length=10)


class DeliveryUpdate(Input):
    version: int = Field(gt=0)
    delivery: DeliveryEvidence


class Transition(Input):
    version: int = Field(gt=0)
    status: Status
    reason: str = Field(min_length=1, max_length=2000)
    acceptance: str | None = Field(default=None, max_length=10000)
    delivery: DeliveryEvidence | None = None


class CompleteDevelopment(Input):
    version: int = Field(gt=0)
    mode: Literal["self", "transfer"]
    delivery_note: str = Field(min_length=1, max_length=2000)
    acceptance: str | None = Field(default=None, max_length=10000)
    feedback_note: str | None = Field(default=None, max_length=10000)
    requester_id: int | None = Field(default=None, gt=0)
    transfer_note: str | None = Field(default=None, max_length=2000)
    link: str = Field(default="", max_length=2000)
    delivery: DeliveryEvidence | None = None
    requester_confirmed: bool = False

    @model_validator(mode="after")
    def check_mode(self):
        if not self.delivery_note.strip():
            raise ValueError("请填写开发完成说明")
        if self.mode == "self" and not (self.feedback_note or "").strip():
            raise ValueError("本人验收须填写使用效果或验收意见")
        if self.mode == "transfer" and (
            not self.requester_id or not (self.transfer_note or "").strip()
        ):
            raise ValueError("转交验收须选择实际需求人并填写转交说明")
        return self


class FollowUp(Input):
    version: int = Field(gt=0)
    content: str = Field(min_length=1, max_length=10000)


class EntryInput(Input):
    version: int | None = Field(default=None, gt=0)
    kind: Literal["communication", "time", "feedback"]
    content: str = Field(min_length=1, max_length=10000)
    link: str = Field(default="", max_length=2000)
    work_date: date | None = None
    minutes: int | None = Field(default=None, gt=0, le=1440)
    rating: int | None = Field(default=None, ge=1, le=5)
    outcome: Literal["accepted", "rework", "comment"] | None = None
    requester_confirmed: bool = False

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "time":
            if not self.work_date or self.minutes is None or self.work_date > date.today():
                raise ValueError("工时须填写不晚于今天的工作日期和分钟数")
        elif self.work_date is not None or self.minutes is not None:
            raise ValueError("只有工时记录可填写工作日期和分钟数")
        if self.kind == "feedback":
            if self.outcome is None:
                raise ValueError("反馈须填写验收结论")
            if self.outcome in {"accepted", "rework"} and self.version is None:
                raise ValueError("验收操作须携带当前需求版本，请刷新后重新操作")
        elif self.rating is not None or self.outcome is not None or self.requester_confirmed:
            raise ValueError("只有反馈记录可填写评分和验收结论")
        return self


class TimeBackfillItem(Input):
    demand_id: int = Field(gt=0)
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    work_date: date
    minutes: int = Field(gt=0, le=1440)

    @model_validator(mode="after")
    def check_month(self):
        if self.work_date > date.today():
            raise ValueError("工作日期不能晚于今天")
        if self.work_date.strftime("%Y-%m") != self.month:
            raise ValueError("工作日期须位于对应补录月份")
        return self


class TimeBackfillInput(Input):
    items: list[TimeBackfillItem] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_items(self):
        keys = {(item.demand_id, item.month) for item in self.items}
        if len(keys) != len(self.items):
            raise ValueError("同一需求同一月份不可重复补录")
        return self


class ReviewCreate(Input):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    subject_id: int = Field(gt=0)
    reviewer_id: int = Field(gt=0)
    template: Literal["employee", "manager"]


class Scores(Input):
    efficiency: Literal[0, 1, 2]
    delivery: Literal[0, 1, 2]
    process: Literal[0, 1, 2]
    teamwork: Literal[0, 1, 2]
    communication: Literal[0, 1, 2]


class ReviewUpdate(Input):
    version: int = Field(gt=0)
    action: Literal["self", "review", "finalize"]
    scores: Scores | None = None
    comment: str = Field(default="", max_length=10000)


class MemberTaskAction(Input):
    version: int = Field(gt=0)
    action: Literal["complete", "reopen"]
    note: str = Field(min_length=1, max_length=2000)


class FeedbackTransfer(Input):
    version: int = Field(gt=0)
    requester_id: int = Field(gt=0)
    note: str = Field(min_length=1, max_length=2000)
