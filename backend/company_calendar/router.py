"""公司日历端点 —— 读全员、写归人事。"""
from datetime import date, datetime, timedelta
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from company_calendar.models import CompanyCalendarDay
from company_calendar.schemas import (
    MAX_WRITE_SPAN_DAYS,
    CalendarDayOut,
    CalendarRangeUpdate,
)
from database import get_db
from portal.menu_access import require_menu
from company_calendar.event_router import router as event_router

router = APIRouter(prefix="/api/company-calendar", tags=["公司日历"])
router.include_router(event_router)





require_hr_menu = require_menu("hr")

MAX_READ_SPAN_DAYS = 732


def _check_span(start: date, end: date, limit: int) -> None:
    if start > end:
        raise HTTPException(422, "start 不能晚于 end")
    if (end - start).days + 1 > limit:
        raise HTTPException(422, f"日期区间不能超过 {limit} 天")


def _rows_in(db: Session, start: date, end: date):
    return (
        db.query(CompanyCalendarDay)
        .filter(CompanyCalendarDay.day >= start, CompanyCalendarDay.day <= end)
        .order_by(CompanyCalendarDay.day)
        .all()
    )


@router.get("/days", response_model=List[CalendarDayOut])
def list_days(
    start: date,
    end: date,
    db: Session = Depends(get_db),
    _=Depends(get_current_active_user),
):
    """只回**覆盖行**,不补默认值。

    月历页面自行合并默认星期规则；本端点只提供人事维护的例外行。
    """
    _check_span(start, end, MAX_READ_SPAN_DAYS)
    return _rows_in(db, start, end)


@router.put("/days", response_model=List[CalendarDayOut])
def set_days(
    payload: CalendarRangeUpdate,
    db: Session = Depends(get_db),
    user=Depends(require_hr_menu),
):
    """把 [start, end] 每一天设成同一个类型。重复提交结果一致(幂等)。"""
    days = [
        payload.start + timedelta(days=i)
        for i in range((payload.end - payload.start).days + 1)
    ]
    existing = {
        row.day: row
        for row in db.query(CompanyCalendarDay)
        .filter(CompanyCalendarDay.day.in_(days))
        .all()
    }
    now = datetime.now()
    name = getattr(user, "full_name", None) or getattr(user, "username", None)
    for d in days:
        row = existing.get(d)
        if row is None:
            row = CompanyCalendarDay(day=d)
            db.add(row)
        row.day_type = payload.day_type
        row.note = payload.note
        row.updated_by = user.id
        row.updated_by_name = name
        row.updated_at = now
    db.commit()
    return _rows_in(db, payload.start, payload.end)


@router.delete("/days")
def clear_days(
    start: date,
    end: date,
    db: Session = Depends(get_db),
    _=Depends(require_hr_menu),
):
    """删掉区间内的覆盖行 —— 这些天回到默认规则,不是变成"没有作息"。"""
    _check_span(start, end, MAX_WRITE_SPAN_DAYS)
    deleted = (
        db.query(CompanyCalendarDay)
        .filter(CompanyCalendarDay.day >= start, CompanyCalendarDay.day <= end)
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"deleted": deleted}
