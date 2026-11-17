"""Current linked flex-time policy, calculated from saved valid punch timestamps."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from attendance_bi.models import AttendanceDaily


SHANGHAI = ZoneInfo("Asia/Shanghai")


def _minute(value: datetime) -> datetime:
    local = value.replace(tzinfo=SHANGHAI) if value.tzinfo is None else value.astimezone(SHANGHAI)
    return local.replace(second=0, microsecond=0)


def calculate_overtime(record: AttendanceDaily | None) -> dict:
    result = {
        "expected_check_out": None, "overtime_minutes": None,
        "overtime_status": "pending", "overtime_note": None,
    }
    if record is not None and (record.work_date.weekday() >= 5 or record.expected is False):
        return {**result, "overtime_status": "not_applicable", "overtime_note": "双休或休息日不计入"}
    if record is None or record.source_status != "ok" or record.expected is not True:
        return {**result, "overtime_note": "排班或打卡来源待核实"}
    if record.check_in is None:
        return {**result, "overtime_note": "缺少有效上班打卡"}
    check_in = _minute(record.check_in)
    if check_in.date() != record.work_date:
        return {**result, "overtime_note": "上班打卡不在考勤当日，待确认班次"}
    start = datetime.combine(record.work_date, time(8, 30), tzinfo=SHANGHAI)
    if check_in > start + timedelta(minutes=20):
        return {**result, "overtime_note": "上班超过08:50，超弹性时段的下班基准待确认"}
    delay = max(check_in - start, timedelta())
    expected_out = datetime.combine(record.work_date, time(18), tzinfo=SHANGHAI) + delay
    result["expected_check_out"] = expected_out
    if record.check_out is None:
        return {**result, "overtime_note": "缺少有效下班打卡"}
    check_out = _minute(record.check_out)
    if check_out < check_in:
        return {**result, "overtime_note": "下班打卡早于上班打卡，待核实"}
    if check_out < expected_out and {"pending", "missing", "unknown"}.intersection(record.statuses or [record.status]):
        
        
        return {**result, "overtime_note": "已有下班卡早于应下班时间且班段未完整确认，待核实末次下班卡"}
    return {
        **result,
        "overtime_minutes": max(0, int((check_out - expected_out).total_seconds() // 60)),
        "overtime_status": "calculated",
        "overtime_note": "按当前联动规则及有效上下班打卡计算到分钟",
    }


def overtime_totals(records: list[AttendanceDaily | None]) -> dict:
    values = [calculate_overtime(record) for record in records]
    known = [value["overtime_minutes"] for value in values if value["overtime_minutes"] is not None]
    pending = sum(value["overtime_status"] == "pending" for value in values)
    return {
        "overtime_minutes": sum(known) if known or not pending else None,
        "overtime_days": sum(minutes > 0 for minutes in known),
        "overtime_pending_days": pending,
    }
