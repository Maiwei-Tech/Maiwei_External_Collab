"""Weekly browsing of retained quotes; never reconstruct missing historical prices."""
from datetime import date, timedelta


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def period_quotes(rows: list[dict], week_start: date | None, *, today: date) -> dict:
    if week_start and (week_start.weekday() != 0 or week_start > today):
        raise ValueError("请选择周一开始、且不晚于本周的报价周")
    current_week = monday(today)
    weeks = {current_week, current_week - timedelta(days=7)}
    selected = []
    undated = 0
    for row in rows:
        raw_date = row.get("quote_date")
        try:
            quoted = date.fromisoformat(str(raw_date)) if raw_date else None
        except ValueError:
            quoted = None
        if quoted and quoted <= today:
            weeks.add(monday(quoted))
        if not quoted:
            undated += 1
        if week_start:
            keep = quoted is not None and week_start <= quoted <= min(week_start + timedelta(days=6), today)
        else:
            keep = row.get("active", True) and (quoted is None or quoted <= today)
        if keep:
            selected.append(row)
    return {
        "quotes": selected,
        "total": len(selected),
        "week_start": week_start.isoformat() if week_start else None,
        "week_end": (week_start + timedelta(days=6)).isoformat() if week_start else None,
        "current_week_start": current_week.isoformat(),
        "available_weeks": [
            {"start": start.isoformat(), "end": (start + timedelta(days=6)).isoformat()}
            for start in sorted(weeks, reverse=True)
        ],
        "undated_count": undated,
        "period_basis": "按报价日期归周，展示已留存记录；被覆盖且未留存的历史版本无法还原。全部现行报价包含仍有效的沿用价。",
    }
