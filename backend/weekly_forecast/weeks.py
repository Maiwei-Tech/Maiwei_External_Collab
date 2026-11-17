"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import date, timedelta
from typing import List


WEEK_LEN_DAYS = 7


def week_start_of(day: date) -> date:
    """任意一天 → 它所在周的**周一**。ISO 口径:周一 weekday()==0。"""
    return day - timedelta(days=day.weekday())


def week_end_of(start: date) -> date:
    """周一 → 同周周日(含)。用于 BETWEEN 查询的右端点。"""
    return start + timedelta(days=WEEK_LEN_DAYS - 1)


def upcoming_weeks(today: date, count: int = 4, *, include_current: bool = True) -> List[date]:
    """未来 N 周的周一列表。

    include_current=True(默认):从**本周**开始 —— 运营周一填的第一列就是本周,
    与他们现在发给主管的那张表口径一致(截图第一列 7.20-7.26 就是当周)。
    """
    first = week_start_of(today) if include_current else week_start_of(today) + timedelta(days=WEEK_LEN_DAYS)
    return [first + timedelta(days=WEEK_LEN_DAYS * i) for i in range(count)]


def window_weeks(today: date, back: int = 2, forward: int = 3) -> List[date]:
    """看板窗口:往前 back 周 + 本周 + 往后 forward 周的周一列表。

    往前几周是给「预估准不准」看的(那几周实际值已回算完),往后几周是给
    仓库排班/财务备资金看的(那几周只有预估)。
    """
    first = week_start_of(today) - timedelta(days=WEEK_LEN_DAYS * back)
    return [first + timedelta(days=WEEK_LEN_DAYS * i) for i in range(back + 1 + forward)]


def iso_week_label(start: date) -> str:
    """See the collaboration README for environment and data scope."""
    end = week_end_of(start)
    iso_year, iso_week, _ = start.isocalendar()
    return f"{iso_year}-W{iso_week}({start.month}/{start.day}-{end.month}/{end.day})"


def parse_week_start(value) -> date:
    """把外部传来的值收敛成周一 date。**任何非周一的输入都会被吸附到所在周的周一** ——
    这样即使前端传了周三,也不会在库里造出一个「半周」的重复行。
    """
    if isinstance(value, date):
        return week_start_of(value)
    s = str(value or "").strip()
    if not s:
        raise ValueError("week_start 不能为空")
    return week_start_of(date.fromisoformat(s[:10]))
