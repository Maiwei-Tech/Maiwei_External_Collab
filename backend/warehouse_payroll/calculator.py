"""Pure payroll calculations. No credentials, database, network, or desktop imports."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HOURLY_RATE = 16
DEPARTMENT_ID = 1052068610
SHANGHAI = ZoneInfo("Asia/Shanghai")
RULES = [
    {"key": "legacy_winter", "label": "原冬季作息", "date_range": "2026-04-01之前",
     "periods": [{"label": "上午", "start": "08:30", "end": "12:00"},
                 {"label": "下午", "start": "13:00", "end": "20:00"},
                 {"label": "加班", "start": "20:30", "end": None}]},
    {"key": "legacy_summer", "label": "原作息", "date_range": "2026-04-01至2026-10-05",
     "periods": [{"label": "上午", "start": "08:30", "end": "12:00"},
                 {"label": "下午", "start": "13:30", "end": "18:00"},
                 {"label": "加班", "start": "18:30", "end": None}]},
    {"key": "october_6", "label": "10月6日特殊作息", "date_range": "2026-10-06（上午不上班）",
     "periods": [{"label": "下午", "start": "12:00", "end": "17:30"},
                 {"label": "加班", "start": "18:00", "end": None}]},
    {"key": "october_7", "label": "新作息", "date_range": "2026-10-07起",
     "periods": [{"label": "上午", "start": "08:30", "end": "12:00"},
                 {"label": "下午", "start": "13:00", "end": "17:30"},
                 {"label": "加班", "start": "18:00", "end": None}]},
]
PENDING_STATUSES = {"missing_punch", "source_error", "invalid_record", "cross_day"}


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(value)


def schedule(work_date):
    work_date = as_date(work_date)
    if work_date < date(2026, 4, 1):
        return RULES[0]
    if work_date <= date(2026, 10, 5):
        return RULES[1]
    return RULES[2] if work_date == date(2026, 10, 6) else RULES[3]


def deduplicate_punches(punches, gap=30):
    """影刀原口径：相邻不超过30分钟链式合并，只保留每组最后一张。"""
    ordered = sorted(punches)
    result = []
    for minute in ordered:
        if result and minute - result[-1] <= gap:
            result[-1] = minute
        else:
            result.append(minute)
    return result


def _minute(value):
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def calculate_day(work_date, records, *, source_error=None):
    work_date = as_date(work_date)
    result = {"date": work_date.isoformat(), "status": "calculated", "message": "已核算",
              "rule": schedule(work_date)["key"], "punches": [], "effective_punches": [],
              "segments": [], "minutes": None, "hours": None, "wages": None}

    def pending(status, message):
        result.update(status=status, message=message)
        return result

    if source_error:
        return pending("source_error", str(source_error))
    if not isinstance(records, list):
        return pending("invalid_record", "打卡数据格式异常，请核实")
    if not records:
        
        result.update(status="no_records", message="无打卡", minutes=0, hours=0, wages=0)
        return result
    minutes, invalid, cross_day = [], False, False
    for record in records:
        value = record.get("user_check_time") if isinstance(record, dict) else record
        if not isinstance(value, str) or not value.strip():
            invalid = True
            continue
        result["punches"].append(value)
        try:
            if len(value.strip()) < 19 or value.strip()[10] not in {" ", "T"}:
                raise ValueError("time-of-day missing")
            stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                stamp = stamp.astimezone(SHANGHAI)
            if stamp.date() != work_date:
                cross_day = True
            minutes.append(stamp.hour * 60 + stamp.minute)
        except ValueError:
            invalid = True
    if cross_day:
        return pending("cross_day", "存在跨日打卡，需人工核实，未截断为当天时间")
    if invalid:
        return pending("invalid_record", "存在无法解析的打卡，需人工核实")
    punches = deduplicate_punches(minutes)
    result["effective_punches"] = [_clock(m) for m in punches]
    if len(punches) < 2:
        return pending("missing_punch", "去重后不足两次打卡，无法确认完整工时")
    first, last = punches[0], punches[-1]
    total = 0
    for period in schedule(work_date)["periods"]:
        start = max(first, _minute(period["start"]))
        end = min(last, _minute(period["end"])) if period["end"] else last
        duration = max(0, end - start) // 30 * 30
        if duration >= 30:
            result["segments"].append({"label": period["label"], "start": _clock(start),
                                       "end": _clock(end), "minutes": duration})
            total += duration
    result.update(minutes=total, hours=total / 60, wages=round(total / 60 * HOURLY_RATE, 2))
    return result


def build_report(week_start, employees):
    """Accept raw employees: {userid/name/days:[{date,records,status,error?}]}."""
    week_start = as_date(week_start)
    if week_start.weekday() != 0:
        raise ValueError("周开始日期必须为周一")
    output = []
    for employee in employees:
        by_date = {str(item["date"]): item for item in employee.get("days", [])}
        days = []
        for offset in range(7):
            work_date = week_start + timedelta(days=offset)
            raw = by_date.get(work_date.isoformat())
            error = None
            if raw is None:
                error = "此日数据尚未获取"
            elif raw.get("status", "ok") != "ok":
                error = raw.get("error") or "此日打卡获取失败，请重试"
            days.append(calculate_day(work_date, raw.get("records") if raw else [], source_error=error))
        pending_days = [d["date"] for d in days if d["status"] in PENDING_STATUSES]
        known_minutes = sum(d["minutes"] for d in days if d["minutes"] is not None)
        known_hours = known_minutes / 60
        known_wages = round(known_hours * HOURLY_RATE, 2)
        name_error = employee.get("name_error") or ""
        complete = not pending_days and not name_error
        output.append({"user_id": str(employee.get("userid") or employee.get("user_id")),
                       "name": employee.get("name") or str(employee.get("userid")), "name_error": name_error,
                       "status": "complete" if complete else "pending", "days": days,
                       "pending_days": pending_days, "known_hours": known_hours, "known_wages": known_wages,
                       "total_hours": known_hours if complete else None,
                       "total_wages": known_wages if complete else None})
    complete_count = sum(e["status"] == "complete" for e in output)
    known_hours = sum(e["known_hours"] for e in output)
    known_wages = round(sum(e["known_wages"] for e in output), 2)
    all_complete = complete_count == len(output)
    return {"week_start": week_start.isoformat(), "week_end": (week_start + timedelta(days=6)).isoformat(),
            "hourly_rate": HOURLY_RATE, "employees": output,
            "summary": {"employee_count": len(output), "complete_employees": complete_count,
                        "pending_employees": len(output) - complete_count,
                        "pending_days": sum(len(e["pending_days"]) for e in output),
                        "known_hours": known_hours, "known_wages": known_wages,
                        "total_hours": known_hours if all_complete else None,
                        "total_wages": known_wages if all_complete else None}}
