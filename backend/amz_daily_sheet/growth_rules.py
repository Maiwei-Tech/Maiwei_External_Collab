"""周五销量翻倍：两个完整七天、前期至少五件，不截取销量榜。"""
from datetime import timedelta
from math import isfinite

from .weekly_rules import CN_TZ

MIN_BASELINE = 5


def periods(run_date):
    if run_date.weekday() != 4:
        raise ValueError("销量翻倍提醒的执行日期必须是周五")
    return run_date - timedelta(days=14), run_date - timedelta(days=7), run_date


def in_window(now, stage):
    local = now.astimezone(CN_TZ)
    minute = local.hour * 60 + local.minute
    return local.weekday() == 4 and (
        995 <= minute < 1015 if stage == "scan" else 1020 <= minute < 1045)


def analyze(daily, run_date, *, missing=(), invalid=()):
    first, split, end = periods(run_date)
    if missing:
        return []
    hits = []
    for asin, days in daily.items():
        if asin in invalid:
            continue
        values = [days.get((first + timedelta(days=i)).isoformat(), 0) for i in range(14)]
        if any(not isfinite(value) or value < 0 for value in values):
            continue
        previous, current = sum(values[:7]), sum(values[7:])
        if previous >= MIN_BASELINE and current >= previous * 2:
            hits.append({"asin": asin, "previous_units": previous, "units": current,
                         "multiple": current / previous, "increase": current - previous})
    return sorted(hits, key=lambda row: (-row["increase"], -row["units"], row["asin"]))
