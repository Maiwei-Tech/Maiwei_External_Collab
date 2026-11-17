"""Company-calendar denominator for the monthly artwork heatmap only."""
import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from company_calendar.models import CompanyCalendarDay
from company_calendar.rules import is_workday


def load_month_calendar(db, start: date, next_month: date):
    """Bound the Portal read to one month; failure is distinct from no overrides."""
    if db is None:
        return None
    try:
        
        
        with db.connection().begin_nested():
            return dict(db.connection().execute(select(
                CompanyCalendarDay.day, CompanyCalendarDay.day_type,
            ).where(CompanyCalendarDay.day >= start,
                    CompanyCalendarDay.day < next_month)).all())
    except SQLAlchemyError:
        logging.getLogger(__name__).warning('artwork.month_calendar_unavailable')
        return None


def month_average_basis(start: date, next_month: date, report_date: date, today: date, overrides):
    last = next_month - timedelta(days=1)
    current = (start.year, start.month) == (today.year, today.month)
    if current:
        end = min(report_date if start <= report_date <= last else today, today)
    else:
        end = last if last < today else None
    workdays = None
    if overrides is not None:
        workdays = sum(
            is_workday(start + timedelta(days=n), overrides)
            for n in range((end - start).days + 1)
        ) if end else 0
    return {'startDate': start.isoformat(), 'endDate': end.isoformat() if end else None,
            'workdays': workdays, 'isCurrentMonth': current,
            'status': ('unavailable' if overrides is None else 'available' if workdays else 'no_workdays')}


def monthly_average(days, values, basis):
    total = sum(float(value or 0) for day, value in zip(days, values)
                if basis['endDate'] and day.isoformat() <= basis['endDate'])
    count = basis['workdays']
    return round(total, 3), round(total / count, 1) if count else None
