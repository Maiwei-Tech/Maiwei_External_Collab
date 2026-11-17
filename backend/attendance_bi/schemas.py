"""Read API contract. Counts describe known records; an incomplete rate is null."""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


AttendanceStatus = Literal[
    "normal", "late", "early_leave", "missing", "leave", "absent", "rest",
    "unknown", "pending", "business_trip", "outside",
]
AttendanceMetric = Literal["expected", "attended", "confirmed", "late", "leave", "leave_unknown", "missing", "unknown", "pending", "overtime", "overtime_pending"]
AttendanceView = Literal["daily", "people"]
SYNC_SCHEDULE_LABEL = "每天 09:30、22:00（北京时间）"


class DepartmentOut(BaseModel):
    id: int
    name: str


class ScopeOut(BaseModel):
    kind: Literal["all", "team", "self"]
    label: str


class SyncOut(BaseModel):
    last_success_at: datetime | None
    last_status: Literal["success", "failed", "never", "running", "partial"]
    covered_days: int
    coverage_complete: bool
    message: str | None
    schedule: str = SYNC_SCHEDULE_LABEL


class SummaryOut(BaseModel):
    late_count: int | None
    missing_count: int | None
    leave_minutes: float | None
    late_count_pending_days: int
    missing_count_pending_days: int
    leave_minutes_pending_days: int
    overtime_minutes: int | None
    overtime_days: int
    overtime_people: int
    overtime_pending_days: int
    overtime_pending_people: int
    expected: int | None
    attended: int | None
    attendance_rate: float | None
    arrival_rate: float | None
    confirmed_expected: int
    confirmed_attended: int
    confirmed_attendance_rate: float | None
    late: int | None
    leave: int | None
    leave_unknown: int
    absent: int | None
    missing: int
    unknown: int
    pending: int
    expected_people: int
    attended_people: int
    confirmed_people: int
    late_people: int
    leave_people: int
    leave_unknown_people: int
    missing_people: int
    unknown_people: int
    pending_people: int


class TrendOut(BaseModel):
    day: date
    expected: int | None
    attended: int | None
    attendance_rate: float | None
    arrival_rate: float | None
    confirmed_expected: int
    confirmed_attended: int
    confirmed_attendance_rate: float | None
    unknown: int
    pending: int


class GroupOut(DepartmentOut):
    expected: int | None
    attended: int | None
    attendance_rate: float | None
    arrival_rate: float | None
    confirmed_expected: int
    confirmed_attended: int
    confirmed_attendance_rate: float | None
    unknown: int
    pending: int
    expected_people: int
    attended_people: int


class RowOut(BaseModel):
    late_count: int | None
    missing_count: int | None
    leave_minutes: float | None
    expected_check_out: datetime | None
    overtime_minutes: int | None
    overtime_status: Literal["calculated", "pending", "not_applicable"]
    overtime_note: str | None
    user_id: int
    work_date: date
    name: str
    departments: list[DepartmentOut]
    check_in: datetime | None
    check_out: datetime | None
    status: AttendanceStatus
    status_label: str
    statuses: list[AttendanceStatus]
    leave_types: list[str] | None
    expected: bool | None
    attended: bool | None
    expected_punches: int | None
    actual_punches: int | None
    source_status: Literal["ok", "unmapped", "no_data"]
    updated_at: datetime | None


class PersonRowOut(BaseModel):
    late_count: int | None
    missing_count: int | None
    leave_minutes: float | None
    late_count_pending_days: int
    missing_count_pending_days: int
    leave_minutes_pending_days: int
    overtime_minutes: int | None
    overtime_days: int
    overtime_pending_days: int
    user_id: int
    name: str
    departments: list[DepartmentOut]
    expected_days: int
    attended_days: int
    confirmed_days: int
    late_days: int
    leave_days: int
    leave_unknown_days: int
    missing_days: int
    unknown_days: int
    pending_days: int
    leave_types: list[str] | None
    updated_at: datetime | None


class OverviewOut(BaseModel):
    day: date
    start_date: date
    end_date: date
    day_count: int
    workday_count: int
    view: AttendanceView
    scope: ScopeOut
    sync: SyncOut
    summary: SummaryOut
    trend: list[TrendOut]
    groups: list[GroupOut]
    departments: list[DepartmentOut]
    rows: list[RowOut | PersonRowOut]
    total: int
    page: int
    page_size: int
