"""飞书工作日结果归一化：不用星期、固定上下班时间或缺数据推导旷工。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from attendance_bi.feishu_client import AttendanceSyncError
from attendance_bi.leave_types import UNKNOWN_LEAVE_TYPE
from attendance_bi.leave_duration import leave_minutes


SHANGHAI = ZoneInfo("Asia/Shanghai")
STATUS_ORDER = ("unknown", "absent", "missing", "late", "early_leave", "leave",
                "business_trip", "outside", "rest", "pending", "normal")
RESULT_STATUS = {"Normal": "normal", "SystemCheck": "normal", "Late": "late",
                 "SeriousLate": "late", "Early": "early_leave", "Lack": "missing"}
SUPPLEMENT_STATUS = {"Travel": "business_trip", "Leave": "leave", "GoOut": "outside",
                     "FieldPunch": "outside"}


def local_now() -> datetime:
    return datetime.now(SHANGHAI).replace(tzinfo=None)


def parse_day(value) -> date:
    try:
        return datetime.strptime(str(value), "%Y%m%d").date()
    except (ValueError, TypeError):
        raise AttendanceSyncError("invalid_source_date") from None


def parse_time(value, timezone_name="Asia/Shanghai") -> datetime | None:
    if value in (None, "", "0", 0):
        return None
    try:
        if str(value).isdigit():
            result = datetime.fromtimestamp(int(value), SHANGHAI)
        else:
            result = datetime.fromisoformat(str(value))
            if result.tzinfo is None:
                result = result.replace(tzinfo=ZoneInfo(timezone_name or "Asia/Shanghai"))
        return result.astimezone(SHANGHAI).replace(tzinfo=None)
    except (ValueError, TypeError, OverflowError, OSError, KeyError):
        raise AttendanceSyncError("invalid_source_time") from None


def _approval_ranges(approvals, key, window_start, window_end, leave_types=None):
    ranges = []
    for approval in approvals:
        for item in approval.get(key) or []:
            start = parse_time(item.get("start_time"), approval.get("time_zone") or "UTC")
            end = parse_time(item.get("end_time"), approval.get("time_zone") or "UTC")
            if start is None or end is None or end <= start:
                raise AttendanceSyncError("invalid_approval_interval")
            if start < window_end and end > window_start:
                ranges.append((start, end))
                if leave_types is not None:
                    names = item.get("i18n_names") or {}
                    name = names.get("ch") if isinstance(names, dict) else None
                    leave_types.add(name.strip() if isinstance(name, str) and name.strip() else UNKNOWN_LEAVE_TYPE)
    return ranges


def normalize_daily(*, user_id: int, work_date: date, tasks: list[dict],
                    schedule: dict | None, shifts: dict, approvals: list[dict],
                    now: datetime, mapped=True) -> dict:
    result = dict(user_id=user_id, work_date=work_date, check_in=None, check_out=None,
                  status="unknown", statuses=["unknown"], expected=None, attended=None,
                  expected_punches=None, actual_punches=None, has_leave=False, leave_types=None,
                  late_count=None, missing_count=None, leave_minutes=None,
                  source="feishu_it", source_status="no_data" if mapped else "unmapped",
                  source_updated_at=now)
    if not mapped:
        return result
    if not tasks and not schedule and not approvals:
        return result
    result["source_status"] = "ok"
    records = []
    for task in tasks:
        if not isinstance(task.get("records"), list):
            raise AttendanceSyncError("invalid_task_records")
        records.extend(task["records"])
    records = [record for record in records if record.get("task_shift_type", 0) != 1]
    shift_times = [parsed for record in records
                   for field in ("check_in_shift_time", "check_out_shift_time")
                   if (parsed := parse_time(record.get(field))) is not None]
    
    window_start = min(shift_times) if shift_times else datetime.combine(work_date, time.min)
    window_end = max(shift_times) if shift_times else window_start + timedelta(days=1)
    work_windows = [(start, stop) for record in records
                    if (start := parse_time(record.get("check_in_shift_time"))) is not None
                    and (stop := parse_time(record.get("check_out_shift_time"))) is not None and start < stop]
    leave_types = set()
    ranges = {key: _approval_ranges(approvals, key, window_start, window_end,
                                   leave_types if key == "leaves" else None)
              for key in ("leaves", "outs", "trips")}
    statuses = set()
    if ranges["leaves"]:
        statuses.add("leave")
    if ranges["outs"]:
        statuses.add("outside")
    if ranges["trips"]:
        statuses.add("business_trip")
    day_types = set()
    sources = list(tasks) + ([schedule] if schedule else [])
    for source in sources:
        if source.get("is_clear_schedule"):
            continue
        shift_id = str(source.get("shift_id") or "")
        
        if shift_id == "0":
            day_types.add(2)
        elif shift_id in shifts:
            day_types.add(shifts[shift_id]["day_type"])
    if len(day_types) > 1:
        raise AttendanceSyncError("conflicting_daily_schedule")
    day_type = next(iter(day_types), None)
    expected = False if day_type == 2 else True if day_type == 1 else None
    pending = False
    unresolved = False
    known_results = 0
    required = 0
    effective_attendance = False
    punch_keys = set()
    in_times, out_times = [], []
    seen_records = set()
    point_results = {}
    counts_unknown = False
    point_times = {}
    for record in records:
        for direction in ("in", "out"):
            prefix = "check_" + direction
            flow = record.get(prefix + "_record") or {}
            record_id = record.get(prefix + "_record_id") or flow.get("record_id")
            shift_time = parse_time(record.get(prefix + "_shift_time"))
            if record_id and shift_time is not None:
                point_times.setdefault((direction, str(record_id)), set()).add(shift_time)

    def remember_point(direction, shift_time, record_id, outcome):
        nonlocal counts_unknown
        if outcome == "unknown":
            counts_unknown = True
        known_times = point_times.get((direction, str(record_id)), set())
        if len(known_times) > 1:
            counts_unknown = True
        elif shift_time is None and known_times:
            shift_time = next(iter(known_times))
        key = (direction, shift_time) if shift_time is not None else ((direction, str(record_id)) if record_id else None)
        if key is None:
            if outcome in {"late", "missing"}:
                counts_unknown = True
            return
        if key in point_results and point_results[key] != outcome:
            counts_unknown = True
        point_results[key] = outcome

    for record in records:
        
        if record.get("task_shift_type", 0) == 1:
            continue
        signature = tuple(str(record.get(key) or "") for key in (
            "check_in_shift_time", "check_out_shift_time", "check_in_record_id", "check_out_record_id",
            "check_in_result", "check_out_result", "check_in_result_supplement", "check_out_result_supplement")) + tuple(
                str((record.get(f"check_{direction}_record") or {}).get(key) or "")
                for direction in ("in", "out") for key in ("record_id", "check_result", "check_time"))
        if signature in seen_records:
            continue
        seen_records.add(signature)
        for direction, times in (("in", in_times), ("out", out_times)):
            prefix = f"check_{direction}"
            outcome = record.get(prefix + "_result")
            supplement = record.get(prefix + "_result_supplement")
            shift_time = parse_time(record.get(prefix + "_shift_time"))
            flow = record.get(prefix + "_record") or {}
            record_id = record.get(prefix + "_record_id") or flow.get("record_id")
            actual_time = parse_time(flow.get("check_time"))
            flow_pending = flow.get("check_result") == "PendingApproval"
            if flow_pending:
                unresolved = True
            if actual_time is not None and not flow_pending and flow.get("check_result") != "Invalid" and actual_time <= now:
                times.append(actual_time)
                punch_keys.add(str(flow.get("record_id") or record.get(prefix + "_record_id") or actual_time))
                effective_attendance = True
                if flow.get("is_field"):
                    statuses.add("outside")
            if supplement in SUPPLEMENT_STATUS:
                statuses.add(SUPPLEMENT_STATUS[supplement])
            covered = supplement in ("Leave", "Travel", "GoOut")
            if shift_time:
                for key, status in (("leaves", "leave"), ("outs", "outside"), ("trips", "business_trip")):
                    
                    if any((start <= shift_time < end if direction == "in" else start < shift_time <= end)
                           for start, end in ranges[key]):
                        statuses.add(status)
                        covered = True
            if outcome == "NoNeedCheck" or covered:
                remember_point(direction, shift_time, record_id, "covered")
                known_results += 1
                continue
            if outcome in RESULT_STATUS or outcome == "Todo":
                required += 1
            if outcome not in RESULT_STATUS and outcome != "Todo":
                remember_point(direction, shift_time, record_id, "unknown")
                unresolved = True
                continue
            if flow_pending:
                remember_point(direction, shift_time, record_id, "unknown")
                continue
            if (shift_time is not None and shift_time > now) or outcome == "Todo":
                remember_point(direction, shift_time, record_id, "pending")
                pending = True
                continue
            if outcome in RESULT_STATUS:
                remember_point(direction, shift_time, record_id, RESULT_STATUS[outcome])
                known_results += 1
                statuses.add(RESULT_STATUS[outcome])
                if outcome in ("Normal", "SystemCheck", "Late", "SeriousLate", "Early"):
                    effective_attendance = True
    if in_times:
        result["check_in"] = min(in_times)
    if out_times:
        result["check_out"] = max(out_times)
    if day_type == 2:
        statuses.add("rest")
    elif not records or (not known_results and not pending):
        unresolved = True
    
    if effective_attendance:
        attended = True
    elif day_type == 2:
        attended = False
    elif unresolved or pending:
        attended = None
    else:
        attended = False
    if expected is None:
        unresolved = True
    if unresolved:
        statuses.add("unknown")
    elif pending:
        statuses.add("pending")
    if not statuses:
        
        statuses.add("normal" if expected is True and attended is True else "unknown")
    if len(statuses) > 1:
        statuses.discard("normal")
    ordered = [status for status in STATUS_ORDER if status in statuses]
    if "leave" in statuses and not leave_types:
        
        leave_types.add(UNKNOWN_LEAVE_TYPE)
    result.update(status=ordered[0], statuses=ordered, expected=expected, attended=attended,
                  expected_punches=required if records or expected is False else None,
                  actual_punches=len(punch_keys) if records or expected is False else None,
                  has_leave="leave" in statuses, leave_types=sorted(leave_types))
    if not counts_unknown and (records or expected is False):
        result["late_count"] = sum(value == "late" for value in point_results.values())
        result["missing_count"] = sum(value == "missing" for value in point_results.values())
    result["leave_minutes"] = leave_minutes(
        approvals, window_start=min((start for start, _ in work_windows), default=window_start),
        window_end=max((stop for _, stop in work_windows), default=window_end),
        has_leave=result["has_leave"], has_work_window=bool(work_windows), parse_time=parse_time,
    )
    return result
