"""公司作息规则，供需要在服务端计算工作日的业务复用。"""
from datetime import date

from company_calendar.models import CompanyCalendarDay


def is_workday(day: date, overrides=None) -> bool:
    day_type = (overrides or {}).get(day)
    if day_type is not None:
        return day_type in {"workday", "makeup"}
    return day.weekday() < 5


def load_overrides(db, start_date: date):
    """只读起始日之后的例外；未命中的日期仍走默认星期规则。"""
    return {
        row.day: row.day_type
        for row in db.query(CompanyCalendarDay)
        .filter(CompanyCalendarDay.day >= start_date)
        .all()
    }
