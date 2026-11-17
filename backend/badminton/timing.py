"""Organizer-confirmed dates for the fixed first company tournament."""
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException

LOCAL_ZONE = timezone(timedelta(hours=8))
REGISTRATION_DEADLINE = datetime(2026, 10, 1, tzinfo=LOCAL_ZONE)
MATCH_DATE = date(2026, 10, 23)


def now():
    return datetime.now(LOCAL_ZONE)


def registration_expired():
    return now() >= REGISTRATION_DEADLINE


def require_registration_time():
    if registration_expired():
        raise HTTPException(409, "报名已截止（北京时间 2026 年 9 月 30 日 24:00），名单已锁定")


def overview():
    return {
        "server_time": now().isoformat(),
        "registration_deadline": REGISTRATION_DEADLINE.isoformat(),
        "match_date": MATCH_DATE.isoformat(),
        "match_date_tentative": True,
    }
