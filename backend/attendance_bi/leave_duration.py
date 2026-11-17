"""只计算来源可证明的请假分钟；不将审批跨日总时长重复写到每天。"""
from datetime import timedelta
from decimal import Decimal

from attendance_bi.leave_types import EXCLUDED_LEAVE_TYPES, UNKNOWN_LEAVE_TYPE


def _positive_seconds(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    return value if isinstance(value, int) and value > 0 else None


def _union_seconds(ranges):
    total = 0
    end = None
    for start, stop in sorted(set(ranges)):
        if end is not None:
            start = max(start, end)
        if start < stop:
            total += (stop - start).total_seconds()
            end = stop
    return total


def leave_minutes(approvals, *, window_start, window_end, has_leave, has_work_window, parse_time):
    """interval 是整单秒数；有官方按班次分片时优先合并精确时间范围。"""
    if not has_leave:
        return Decimal(0)
    if not has_work_window:
        return None
    entries = {}
    found = False
    for approval in approvals:
        zone = approval.get("time_zone") or "UTC"
        for item in approval.get("leaves") or []:
            start = parse_time(item.get("start_time"), zone)
            stop = parse_time(item.get("end_time"), zone)
            if start is None or stop is None or not (start < window_end and stop > window_start):
                continue
            found = True
            names = item.get("i18n_names") or {}
            name = names.get("ch") if isinstance(names, dict) else None
            name = name.strip() if isinstance(name, str) else ""
            if not name or name == UNKNOWN_LEAVE_TYPE:
                return None
            if name in EXCLUDED_LEAVE_TYPES:
                continue
            identity = (str(item.get("uniq_id") or item.get("approval_id") or item.get("idempotent_id") or ""),
                        start, stop, name)
            details = item.get("leave_detail_range_objs")
            if details:
                if not isinstance(details, list):
                    return None
                ranges = []
                for detail in details:
                    if not isinstance(detail, dict) or not isinstance(detail.get("time_ranges"), list):
                        return None
                    for period in detail["time_ranges"]:
                        if not isinstance(period, dict):
                            return None
                        begin = _positive_seconds(period.get("start_time_stamp"))
                        end = _positive_seconds(period.get("end_time_stamp"))
                        if begin is None or end is None or begin >= end:
                            return None
                        begin, end = parse_time(begin), parse_time(end)
                        if begin < start or end > stop:
                            return None
                        begin, end = max(begin, window_start), min(end, window_end)
                        if begin < end:
                            ranges.append((begin, end))
                measure = ("ranges", tuple(sorted(set(ranges))))
            else:
                seconds = _positive_seconds(item.get("interval"))
                within_shift = window_start <= start < stop <= window_end and window_end - window_start < timedelta(days=1)
                if seconds is None or seconds > (stop - start).total_seconds() or not within_shift:
                    return None
                measure = ("seconds", seconds)
            if identity in entries and entries[identity] != measure:
                return None
            entries[identity] = measure
    if not found:
        
        return None
    exact_ranges, seconds = [], 0
    items = list(entries.items())
    for index, ((_, start, stop, _), (kind, value)) in enumerate(items):
        if kind == "ranges":
            exact_ranges.extend(value)
            continue
        
        if any(start < other_key[2] and stop > other_key[1]
               for other_index, (other_key, _) in enumerate(items) if other_index != index):
            return None
        seconds += value
    return (Decimal(str(seconds + _union_seconds(exact_ranges))) / Decimal(60)).quantize(Decimal("0.0001"))
