"""Scoped attendance read model; all aggregations and exports use the same roster."""
import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import Session

from attendance_bi.access import resolve_scope
from attendance_bi.leave_types import EXCLUDED_LEAVE_TYPES, UNKNOWN_LEAVE_TYPE
from attendance_bi.models import AttendanceDaily, AttendanceSyncRun
from attendance_bi.overtime import calculate_overtime, overtime_totals
from attendance_bi.schemas import AttendanceMetric, AttendanceView, SYNC_SCHEDULE_LABEL


SHANGHAI = ZoneInfo("Asia/Shanghai")
STATUS_LABELS = {
    "normal": "正常", "late": "迟到", "early_leave": "早退", "missing": "缺卡",
    "leave": "请假", "absent": "缺勤", "rest": "休息", "unknown": "待同步 / 待核实",
    "business_trip": "出差", "outside": "外出", "pending": "考勤进行中",
}
RATE_FIELDS = ("expected", "attended", "attendance_rate", "confirmed_expected", "confirmed_attended",
               "confirmed_attendance_rate", "unknown", "pending", "arrival_rate")
COUNT_METRICS = ("expected", "attended", "confirmed", "late", "leave", "leave_unknown",
                 "missing", "unknown", "pending", "overtime", "overtime_pending")
MEASURE_FIELDS = ("late_count", "missing_count", "leave_minutes")


def local_timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=SHANGHAI) if value.tzinfo is None else value.astimezone(SHANGHAI)


def _has_status(record: AttendanceDaily | None, status: str) -> bool:
    return record is not None and status in (record.statuses or [record.status])


def _is_unknown(record: AttendanceDaily | None) -> bool:
    return (record is None or _has_status(record, "unknown") or record.expected is None
            or (record.expected is True and record.attended is None and not _has_status(record, "pending")))


def _is_pending(record: AttendanceDaily | None) -> bool:
    return _has_status(record, "pending") and not _is_unknown(record)


def _is_confirmed(record: AttendanceDaily | None) -> bool:
    return not _is_unknown(record) and not _is_pending(record)


def _is_counted_leave(record: AttendanceDaily | None) -> bool:
    return _has_status(record, "leave") and any(
        name not in EXCLUDED_LEAVE_TYPES and name != UNKNOWN_LEAVE_TYPE
        for name in (record.leave_types or [])
    )


def _is_unknown_leave(record: AttendanceDaily | None) -> bool:
    return _has_status(record, "leave") and (
        not record.leave_types or UNKNOWN_LEAVE_TYPE in record.leave_types
    )


def _matches_metric(record: AttendanceDaily | None, metric: AttendanceMetric) -> bool:
    if metric == "overtime":
        return (calculate_overtime(record)["overtime_minutes"] or 0) > 0
    if metric == "overtime_pending":
        return calculate_overtime(record)["overtime_status"] == "pending"
    if metric == "unknown":
        return _is_unknown(record)
    if metric == "pending":
        return _is_pending(record)
    if metric == "leave":
        return _is_counted_leave(record)
    if metric == "leave_unknown":
        return _is_unknown_leave(record)
    if record is None:
        return False
    if metric == "expected":
        return record.expected is True
    if metric == "attended":
        return record.expected is True and record.attended is True
    if metric == "confirmed":
        
        return _is_confirmed(record) and record.expected is True
    return _has_status(record, metric)


def _measure_totals(records: list[AttendanceDaily | None]) -> dict:
    result = {}
    for field in MEASURE_FIELDS:
        values = [getattr(record, field) if record is not None else None for record in records]
        known = [value for value in values if value is not None]
        pending = sum(value is None for value in values)
        result[field] = sum(known) if known or not pending else None
        result[f"{field}_pending_days"] = pending
    return result


def summarize(records: list[AttendanceDaily | None]) -> dict:
    scheduled = [r for r in records if r is not None and r.expected is not None]
    confirmed = [r for r in records if _is_confirmed(r)]
    unknown = sum(_is_unknown(r) for r in records)
    pending = sum(_is_pending(r) for r in records)
    expected = sum(r.expected is True for r in scheduled)
    attended = sum(r.expected is True and r.attended is True for r in scheduled)
    confirmed_expected = sum(r.expected is True for r in confirmed)
    confirmed_attended = sum(r.expected is True and r.attended is True for r in confirmed)
    available = bool(scheduled) or not records
    evidence_available = any(r is not None and r.source_status == "ok" for r in records) or not records
    return {
        "expected": expected if available else None,
        "attended": attended if available else None,
        "attendance_rate": round(attended / expected * 100, 1) if expected and not unknown and not pending else None,
        "arrival_rate": round(attended / expected * 100, 1) if expected else None,
        "confirmed_expected": confirmed_expected,
        "confirmed_attended": confirmed_attended,
        "confirmed_attendance_rate": round(confirmed_attended / confirmed_expected * 100, 1) if confirmed_expected else None,
        "late": sum(_has_status(r, "late") for r in records) if evidence_available else None,
        "leave": sum(_is_counted_leave(r) for r in records) if evidence_available else None,
        "leave_unknown": sum(_is_unknown_leave(r) for r in records),
        
        
        "absent": None,
        "missing": sum(_has_status(r, "missing") for r in records),
        "unknown": unknown,
        "pending": pending,
        **_measure_totals(records),
        **overtime_totals(records),
    }


def _people_counts(records_by_user: dict[int, list[AttendanceDaily | None]], metrics=COUNT_METRICS) -> dict:
    return {f"{metric}_people": sum(any(_matches_metric(record, metric) for record in records)
                                     for records in records_by_user.values())
            for metric in metrics}


def _person_row(member, records: list[AttendanceDaily | None], visible_departments: dict) -> dict:
    leave_names = {name for record in records if _has_status(record, "leave")
                   for name in (record.leave_types or [UNKNOWN_LEAVE_TYPE])}
    return {
        "user_id": member.id, "name": member.full_name,
        "departments": [visible_departments[d.id] for d in member.departments if d.id in visible_departments],
        **{f"{metric}_days": sum(_matches_metric(record, metric) for record in records)
           for metric in COUNT_METRICS},
        **_measure_totals(records),
        **overtime_totals(records),
        "leave_types": sorted(leave_names) if leave_names else
                       ([] if any(record is not None and record.leave_types is not None for record in records) else None),
        "updated_at": max((local_timestamp(record.source_updated_at) for record in records
                           if record is not None and record.source_updated_at is not None), default=None),
    }


def _sync_info(db: Session, start_date: date, end_date: date) -> dict:
    runs = db.query(AttendanceSyncRun).filter(
        AttendanceSyncRun.start_date <= end_date, AttendanceSyncRun.end_date >= start_date,
    ).order_by(AttendanceSyncRun.id.desc()).all()
    latest = runs[0] if runs else None
    successes = [run for run in runs if run.status == "success"]
    success = successes[0] if successes else None
    
    windows = sorted((max(run.start_date, start_date), min(run.end_date, end_date))
                     for run in successes)
    covered_days = 0
    covered_through = None
    for start, end in windows:
        if covered_through is not None:
            start = max(start, covered_through + timedelta(days=1))
        if start <= end:
            covered_days += (end - start).days + 1
            covered_through = end
    day_count = (end_date - start_date).days + 1
    coverage_complete = covered_days == day_count
    status = latest.status if latest else "never"
    if status == "success" and not coverage_complete:
        status = "partial"
    message = {
        "failed": "最近一次同步失败，已保留上次数据；请联系管理员检查 IT-机器人的考勤权限。",
        "running": "正在同步，当前展示上次已完成的数据。",
        "never": "所选日期尚未同步，等待每日更新或由管理员回填。",
    }.get(status)
    if not coverage_complete and status != "never":
        coverage_message = f"所选区间已完成同步 {covered_days}/{day_count} 天，其余日期待同步。"
        message = f"{message}{coverage_message}" if message else coverage_message
    return {
        "last_success_at": local_timestamp(success.finished_at) if success else None,
        "last_status": status, "message": message, "schedule": SYNC_SCHEDULE_LABEL,
        "covered_days": covered_days, "coverage_complete": coverage_complete,
    }


def _date_range(day: date | None, start_date: date | None, end_date: date | None) -> tuple[date, date]:
    if day is not None and (start_date is not None or end_date is not None):
        raise HTTPException(422, "day 与日期范围不能同时提供")
    if (start_date is None) != (end_date is None):
        raise HTTPException(422, "开始日期和结束日期须同时提供")
    if start_date is None:
        start_date = end_date = day or datetime.now(SHANGHAI).date()
    if start_date < date(2000, 1, 1) or end_date < date(2000, 1, 1):
        raise HTTPException(422, "考勤日期须为 2000 年及以后")
    if start_date > end_date:
        raise HTTPException(422, "开始日期不能晚于结束日期")
    if end_date > datetime.now(SHANGHAI).date():
        raise HTTPException(422, "考勤日期不能晚于今天")
    if (end_date - start_date).days >= 366:
        raise HTTPException(422, "考勤查询范围最多 366 天")
    return start_date, end_date


def overview(db: Session, user, day: date | None = None, *,
             start_date: date | None = None, end_date: date | None = None,
             department_id: int | None = None, user_id: int | None = None, view: AttendanceView = "daily",
             keyword: str = "", status: str | None = None, metric: AttendanceMetric | None = None, page: int = 1,
             page_size: int = 20, export: bool = False) -> dict:
    start_date, end_date = _date_range(day, start_date, end_date)
    day_count = (end_date - start_date).days + 1
    days = [start_date + timedelta(days=offset) for offset in range(day_count)]
    days = [current_day for current_day in days if current_day.weekday() < 5]
    scope = resolve_scope(db, user)
    visible_departments = {d.id: {"id": d.id, "name": d.name} for d in scope.departments}
    if department_id is not None and department_id not in visible_departments:
        raise HTTPException(403, "无权查看该小组的考勤")
    members = [u for u in scope.users if department_id is None or
               any(d.id == department_id for d in u.departments)]
    if user_id is not None:
        if not any(member.id == user_id for member in members):
            raise HTTPException(403, "无权查看该员工的考勤")
        members = [member for member in members if member.id == user_id]
    members.sort(key=lambda member: member.id)
    member_ids = [u.id for u in members]
    trend_start = start_date - timedelta(days=6) if day_count == 1 else start_date
    records = db.query(AttendanceDaily).filter(
        AttendanceDaily.user_id.in_(member_ids),
        AttendanceDaily.work_date.between(trend_start, end_date),
    ).all() if member_ids else []
    by_key = {(r.user_id, r.work_date): r for r in records}
    by_user = {uid: [by_key.get((uid, current_day)) for current_day in days] for uid in member_ids}
    summary = summarize([record for user_records in by_user.values() for record in user_records])
    summary.update(_people_counts(by_user))
    trend = []
    for offset in range((end_date - trend_start).days + 1):
        current_day = trend_start + timedelta(days=offset)
        if current_day.weekday() >= 5:
            continue
        metrics = summarize([by_key.get((uid, current_day)) for uid in member_ids])
        trend.append({"day": current_day, **{k: metrics[k] for k in RATE_FIELDS}})
    groups = []
    for did, department in visible_departments.items():
        group_members = [u for u in members if any(d.id == did for d in u.departments)]
        if not group_members:
            continue
        metrics = summarize([by_key.get((u.id, current_day)) for current_day in days for u in group_members])
        groups.append({**department, **{k: metrics[k] for k in RATE_FIELDS},
                       **_people_counts({u.id: by_user[u.id] for u in group_members}, ("expected", "attended"))})
    rows = []
    needle = keyword.strip().casefold()
    detail_members = [member for member in members if not needle or needle in member.full_name.casefold()]
    total = 0
    if view == "people":
        for member in detail_members:
            user_records = by_user[member.id]
            if not any((not status or _has_status(record, status) or (record is None and status == "unknown"))
                       and (not metric or _matches_metric(record, metric)) for record in user_records):
                continue
            total += 1
            if export or (page - 1) * page_size <= total - 1 < page * page_size:
                rows.append(_person_row(member, user_records, visible_departments))
    for current_day in (reversed(days) if view == "daily" else []):
        for member in detail_members:
            record = by_key.get((member.id, current_day))
            row_status = record.status if record else "unknown"
            statuses = (record.statuses or [row_status]) if record else ["unknown"]
            if status and status not in statuses:
                continue
            if metric and not _matches_metric(record, metric):
                continue
            total += 1
            if not export and not (page - 1) * page_size <= total - 1 < page * page_size:
                continue
            rows.append({
                "user_id": member.id, "work_date": current_day, "name": member.full_name,
                "departments": [visible_departments[d.id] for d in member.departments
                                if d.id in visible_departments],
                "check_in": local_timestamp(record.check_in) if record else None,
                "check_out": local_timestamp(record.check_out) if record else None,
                **calculate_overtime(record),
                "status": row_status, "status_label": STATUS_LABELS.get(row_status, STATUS_LABELS["unknown"]),
                "statuses": statuses,
                "leave_types": record.leave_types if record else None,
                "expected": record.expected if record else None,
                "attended": record.attended if record else None,
                "expected_punches": record.expected_punches if record else None,
                "actual_punches": record.actual_punches if record else None,
                **{field: getattr(record, field) if record is not None else None for field in MEASURE_FIELDS},
                "source_status": record.source_status if record else "no_data",
                "updated_at": local_timestamp(record.source_updated_at) if record else None,
            })
    return {
        "day": end_date, "start_date": start_date, "end_date": end_date, "day_count": day_count,
        "workday_count": len(days), "view": view,
        "scope": {"kind": scope.kind, "label": scope.label},
        "sync": _sync_info(db, start_date, end_date), "summary": summary, "trend": trend, "groups": groups,
        "departments": list(visible_departments.values()),
        "total": total, "rows": rows,
        "page": page, "page_size": page_size,
    }


def csv_report(result: dict) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)

    def safe_cell(value):
        text = str(value)
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text

    def timestamp(value):
        return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""

    def measure(value, *, hours=False):
        if value is None:
            return "待核实"
        if hours:
            amount = (Decimal(str(value)) / 60).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            return format(amount, "f").rstrip("0").rstrip(".")
        return value

    if result["view"] == "people":
        writer.writerow(["开始日期", "结束日期", "姓名", "所属小组", "应到天数", "出勤天数", "已确认应到天数",
                         "迟到次数", "请假小时数", "假种待核实天数", "缺卡次数", "待核实天数", "进行中天数",
                         "加班天数", "加班待确认天数", "累计加班分钟",
                         "迟到次数待核实天数", "请假时长待核实天数", "缺卡次数待核实天数",
                         "请假类型", "数据更新时间"])
        for row in result["rows"]:
            writer.writerow([safe_cell(value) for value in [
                result["start_date"].isoformat(), result["end_date"].isoformat(), row["name"],
                " / ".join(d["name"] for d in row["departments"]),
                row["expected_days"], row["attended_days"], row["confirmed_days"],
                measure(row["late_count"]), measure(row["leave_minutes"], hours=True),
                row["leave_unknown_days"], measure(row["missing_count"]),
                row["unknown_days"], row["pending_days"], row["overtime_days"], row["overtime_pending_days"],
                row["overtime_minutes"] if row["overtime_minutes"] is not None else "待确认",
                row["late_count_pending_days"], row["leave_minutes_pending_days"], row["missing_count_pending_days"],
                " / ".join(row["leave_types"] or []) or "—", timestamp(row["updated_at"]),
            ]])
        return "\ufeff" + output.getvalue()

    writer.writerow(["日期", "姓名", "所属小组", "上班打卡", "下班打卡", "状态", "请假类型", "数据更新时间",
                     "应下班时间", "加班分钟", "加班计算说明", "迟到次数", "请假小时数", "缺卡次数"])
    for row in result["rows"]:
        writer.writerow([safe_cell(value) for value in [
            row["work_date"].isoformat(), row["name"], " / ".join(d["name"] for d in row["departments"]),
            timestamp(row["check_in"]), timestamp(row["check_out"]),
            " / ".join(STATUS_LABELS.get(s, STATUS_LABELS["unknown"]) for s in row["statuses"]),
            " / ".join(row["leave_types"] or [UNKNOWN_LEAVE_TYPE]) if "leave" in row["statuses"] else "—",
            timestamp(row["updated_at"]),
            timestamp(row["expected_check_out"]),
            row["overtime_minutes"] if row["overtime_minutes"] is not None else
                ("不计入" if row["overtime_status"] == "not_applicable" else "待确认"),
            row["overtime_note"] or "",
            measure(row["late_count"]), measure(row["leave_minutes"], hours=True), measure(row["missing_count"]),
        ]])
    return "\ufeff" + output.getvalue()
