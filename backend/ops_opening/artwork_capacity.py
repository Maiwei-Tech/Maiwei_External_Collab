"""Company-wide Puhuo artwork capacity in physical sets, based on the current designer roster."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR

from company_calendar.rules import is_workday


def _day(value):
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone(timedelta(hours=8)))
        return value.date()
    return date.fromisoformat(value) if isinstance(value, str) else value


def _sets(value):
    if value is None:
        return None
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        return None
    return n if n.is_finite() and n >= 0 else None


def _display(value):
    return float(round(value, 2)) if value is not None else None


def _lower_rate(known, denominator):
    if known is None or not denominator:
        return None
    return float((Decimal(known) / denominator).quantize(Decimal("0.01"), rounding=ROUND_FLOOR))


def _history(daily, aligned, sets_key, unknown_key):
    if not aligned:
        return None, None, None
    observed = [_sets(row.get(sets_key)) for row in daily]
    known = sum(observed, Decimal(0)) if None not in observed else None
    missing = [row.get(unknown_key) for row in daily]
    unknown = sum(missing) if None not in missing else None
    return known, unknown, known if unknown == 0 else None


def _coverage_limits(stock, known_history, workdays, artists, remaining, next_days):
    if stock is None or not artists or not workdays or not known_history:
        return None, None, None
    
    
    stock_scaled = stock * workdays
    min_need_scaled = known_history * remaining
    carry_max_scaled = max(0, stock_scaled - min_need_scaled)
    max_days = float((stock_scaled / known_history).quantize(Decimal("0.01"), rounding=ROUND_CEILING))
    return (max_days, _lower_rate(max(0, min_need_scaled - stock_scaled), workdays),
            _lower_rate(max(0, known_history * next_days - carry_max_scaled), workdays))


def _period(rate, work_min, work_max, stock_min, stock_max, unconverted):
    period = {"workdays_min": work_min, "workdays_max": work_max, "unconverted_skus": unconverted,
              **dict.fromkeys(("need_sets_min", "need_sets_max", "gap_sets_min", "gap_sets_max",
                               "carry_sets_min", "carry_sets_max"))}
    if rate is None or work_min is None:
        return period, None, None
    need_min, need_max = rate * work_min, rate * work_max
    period.update(need_sets_min=_display(need_min), need_sets_max=_display(need_max))
    if stock_min is None:
        return period, None, None
    carry_min, carry_max = max(0, stock_min - need_max), max(0, stock_max - need_min)
    period.update(gap_sets_min=_display(max(0, need_min - stock_max)),
                  gap_sets_max=_display(max(0, need_max - stock_min)),
                  carry_sets_min=_display(carry_min), carry_sets_max=_display(carry_max))
    
    return period, carry_min, carry_max


def build_artwork_capacity(as_of, *, facts, calendar_overrides, week_pipeline=None):
    """Call only after checking permission to see company-wide Puhuo capacity.

    Empty calendar overrides mean the company's normal weekdays. None means that
    the holiday/makeup calendar could not be checked.
    """
    today = _day(as_of)
    monday = today - timedelta(days=today.weekday())
    start = monday - timedelta(days=28)
    history_dates = [start + timedelta(days=i) for i in range(28)]
    facts, pipeline = facts or {}, week_pipeline or {}
    artists, jobs, unknown_jobs = facts.get("roster_count"), facts.get("backlog_jobs"), facts.get("backlog_unknown")
    known_stock = _sets(facts.get("backlog_sets"))
    stock = known_stock if unknown_jobs == 0 else None
    all_stock = stock
    daily = facts.get("daily") or []
    dated = {_day(row["date"]): row for row in daily}
    aligned = (len(daily) == 28 and set(dated) == set(history_dates)
               and _day(facts.get("history_start")) == start and _day(facts.get("history_end")) == history_dates[-1])
    known_history, unknown_history, history = _history(daily, aligned, "actual_sets", "unknown_jobs")
    all_known_history, all_unknown_history = known_history, unknown_history
    basis, basis_label = "all", "全部铺货作图"
    
    
    if (stock is None or history is None) and facts.get("regular_backlog_unknown") == 0:
        regular_stock = _sets(facts.get("regular_backlog_sets"))
        regular_known, regular_unknown, regular_history = _history(daily, aligned, "regular_sets", "regular_unknown_jobs")
        if regular_stock is not None and regular_history is not None and regular_history > 0:
            basis, basis_label = "regular", "常规单品及关联组"
            known_stock = stock = regular_stock
            known_history, unknown_history, history = regular_known, regular_unknown, regular_history
            jobs, unknown_jobs = facts.get("regular_backlog_jobs"), facts["regular_backlog_unknown"]

    workdays = remaining = remaining_max = next_days = None
    if calendar_overrides is not None:
        workdays = sum(is_workday(day, calendar_overrides) for day in history_dates)
        remaining = sum(is_workday(monday + timedelta(days=i), calendar_overrides)
                        for i in range(today.weekday() + 1, 7))
        remaining_max = remaining + int(is_workday(today, calendar_overrides))
        next_days = sum(is_workday(monday + timedelta(days=i), calendar_overrides) for i in range(7, 14))
    person_days = artists * workdays if artists is not None and workdays is not None else None
    per_person = history / person_days if history is not None and person_days else None
    team = history / workdays if history is not None and workdays else None
    
    rate = team if artists and team and team > 0 else None
    days_left = stock / rate if stock is not None and rate else None
    ready, expected = pipeline.get("ready_now"), pipeline.get("expected_ready")
    incoming = ready + expected if ready is not None and expected is not None else None
    current, carry_min, carry_max = _period(rate, remaining, remaining_max, stock, stock, incoming)
    following, _, _ = _period(rate, next_days, next_days, carry_min, carry_max,
                              (pipeline.get("next_week") or {}).get("new_submissions"))
    current.update(start=today.isoformat(), end=(monday + timedelta(days=6)).isoformat())
    following.update(start=(monday + timedelta(days=7)).isoformat(), end=(monday + timedelta(days=13)).isoformat())
    max_days, current["gap_sets_at_least"], following["gap_sets_at_least"] = _coverage_limits(
        stock, known_history, workdays, artists, remaining, next_days)
    all_max_days, current["all_gap_sets_at_least"], following["all_gap_sets_at_least"] = _coverage_limits(
        all_stock, all_known_history, workdays, artists, remaining, next_days)

    if days_left is not None:
        headline = f"{basis_label}已分配待出图约 {stock:g} 套，按近四周进度可安排约 {_display(days_left):g} 个工作日"
    elif max_days is not None:
        headline = f"{basis_label}在手 {stock:g} 套，按已核实的最低日均交付速度，最多可做 {max_days:g} 个工作日"
    elif stock is None:
        headline = "部分在手任务套数待核实，暂不能判断现有任务够做几天"
    else:
        headline = "当前在手套数已核对，可用的日均交付速度待确认"
    note = ("取当前在岗铺货美工同一份名单，回看前四个完整自然周的实际交付套数。"
            "团队日均为交付套数除以公司工作日，含零产出工作日。人均再除以当前名册人数，作为排班参考。"
            "公司工作日按节假日和调休计算。今天若是工作日，余量按0至1天列区间。"
            "套数缺口只比较已分配待出图任务。本周先用，剩下的留给下周。待提图SKU等主管定套并分配后再纳入。")
    if calendar_overrides is None:
        note += "公司作息日历暂不可用。"
    if history is None:
        note += "历史交付数据尚未核全。"
        if max_days is not None:
            note += "按已核实的最低日均速度，本周只计今天之后的工作日，下周扣除这批任务最多还能结转的套数，列出至少需补的数量。"
    if basis == "regular":
        note += "追加或改图存在尚未定套或仅登记绩效的记录，日均速度和需求区间以常规单品及关联组测算。"
        if all_max_days is not None:
            note += "全部任务另按已核实的最低交付速度列出最多可支撑天数，以及本周和下周至少需补的套数。"
    if artists == 0:
        note += "当前未查到在岗铺货美工。"
    return {
        "status": "available" if days_left is not None else "partial", "headline": headline, "note": note,
        "history_start": start.isoformat(), "history_end": history_dates[-1].isoformat(), "artists": artists,
        "assigned_jobs": jobs, "unknown_jobs": unknown_jobs, "assigned_sets": _display(stock),
        "assigned_known_sets": _display(known_stock), "history_sets": _display(history),
        "history_known_sets": _display(known_history), "history_unknown_jobs": unknown_history,
        "workdays": workdays, "person_days": person_days, "per_person_day_sets": _display(per_person),
        "team_day_sets": _display(team), "backlog_workdays": _display(days_left),
        "basis": basis, "basis_label": basis_label, "all_jobs": facts.get("backlog_jobs"),
        "all_unknown_jobs": facts.get("backlog_unknown"), "all_known_sets": _display(_sets(facts.get("backlog_sets"))),
        "all_history_known_sets": _display(all_known_history), "all_history_unknown_jobs": all_unknown_history,
        "per_person_day_sets_min": _lower_rate(known_history, person_days),
        "team_day_sets_min": _lower_rate(known_history, workdays),
        "all_per_person_day_sets_min": _lower_rate(all_known_history, person_days),
        "all_team_day_sets_min": _lower_rate(all_known_history, workdays), "all_backlog_workdays_max": all_max_days,
        "backlog_workdays_min": _lower_rate(known_stock, rate), "backlog_workdays_max": max_days,
        "this_week": current, "next_week": following,
    }
