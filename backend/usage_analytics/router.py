"""usage_analytics.router - page-view tracking and aggregated usage analytics.

POST /api/usage-analytics/track    Logged-in users report one page visit per route change
GET  /api/usage-analytics/summary  Admin-only aggregate dashboard
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from database import get_db
from perf_cache import cached_endpoint
from portal.acl import user_can_see
from portal.models import Tool
from usage_analytics.models import UsageEvent
from usage_analytics.schemas import (
    FrequentShortcut,
    KpiBlock,
    PageDetailKpi,
    PageIdentity,
    TopPage,
    TopUser,
    TrackEventIn,
    TrendPoint,
    UsageEventRow,
    UsagePageDetail,
    UsageSummary,
    UsageUserDetail,
    UserActivityRow,
    UserDetailKpi,
    UserIdentity,
    UserTrendPoint,
)

router = APIRouter(prefix="/api/usage-analytics", tags=["usage analytics"])
logger = logging.getLogger(__name__)


def _beijing_now() -> datetime:
    """主库 usage_events 使用北京时间裸时间戳，不依赖 Web 主机的本地时区。"""
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def _window_bounds(days: int) -> tuple[datetime, datetime]:
    now = _beijing_now()
    today_start = datetime(now.year, now.month, now.day)
    since = today_start - timedelta(days=days - 1)
    return now, since


def _date_key(value) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _fill_user_trend(days: int, since: datetime, rows) -> list[UserTrendPoint]:
    trend_map = {_date_key(row[0]): int(row[1]) for row in rows}
    trend = []
    for i in range(days):
        day = (since + timedelta(days=i)).date()
        day_str = day.isoformat()
        trend.append(UserTrendPoint(date=day_str, views=trend_map.get(day_str, 0)))
    return trend


def _fill_page_trend(days: int, since: datetime, rows) -> list[TrendPoint]:
    trend_map = {_date_key(row[0]): (int(row[1]), int(row[2])) for row in rows}
    trend = []
    for i in range(days):
        day = (since + timedelta(days=i)).date()
        day_str = day.isoformat()
        views, active_users = trend_map.get(day_str, (0, 0))
        trend.append(TrendPoint(date=day_str, views=views, active_users=active_users))
    return trend


def _event_row(ev: UsageEvent) -> UsageEventRow:
    return UsageEventRow(
        user_id=ev.user_id,
        username=ev.username,
        path=ev.path,
        title=ev.title,
        created_at=ev.created_at.isoformat() if ev.created_at else None,
    )


@router.post("/track")
def track_event(
    payload: TrackEventIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """Record one page visit without interrupting the caller on analytics failure."""
    try:
        path = (payload.path or "").strip()[:255]
        if not path:
            logger.warning(
                "event=usage.track outcome=failure collection_version=%s reason=empty_path",
                payload.collection_version,
            )
            return {"ok": False}
        title = (payload.title or "").strip()[:200] or None
        ev = UsageEvent(
            user_id=user.id,
            username=(getattr(user, "full_name", None) or user.username),
            path=path,
            title=title,
            created_at=_beijing_now(),
        )
        db.add(ev)
        db.flush()
        event_id = ev.id
        db.commit()
    except Exception:
        db.rollback()
        logger.warning(
            "event=usage.track outcome=failure collection_version=%s reason=persistence",
            payload.collection_version,
        )
        return {"ok": False}
    logger.info(
        "event=usage.track outcome=success collection_version=%s event_id=%s",
        payload.collection_version, event_id,
    )
    return {"ok": True}


@router.get("/summary", response_model=UsageSummary)
@cached_endpoint(ttl=60)
def usage_summary(
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    now = _beijing_now()
    today_start = datetime(now.year, now.month, now.day)
    week_start = now - timedelta(days=7)
    since = today_start - timedelta(days=days - 1)

    views_today = (
        db.query(func.count(UsageEvent.id))
        .filter(UsageEvent.created_at >= today_start)
        .scalar()
    ) or 0
    active_today = (
        db.query(func.count(func.distinct(UsageEvent.user_id)))
        .filter(UsageEvent.created_at >= today_start)
        .scalar()
    ) or 0
    active_7d = (
        db.query(func.count(func.distinct(UsageEvent.user_id)))
        .filter(UsageEvent.created_at >= week_start)
        .scalar()
    ) or 0
    users_total_seen = (
        db.query(func.count(func.distinct(UsageEvent.user_id))).scalar()
    ) or 0

    kpi = KpiBlock(
        active_today=active_today,
        views_today=views_today,
        active_7d=active_7d,
        users_total_seen=users_total_seen,
    )

    day_col = func.date(UsageEvent.created_at)
    trend_rows = (
        db.query(
            day_col.label("d"),
            func.count(UsageEvent.id),
            func.count(func.distinct(UsageEvent.user_id)),
        )
        .filter(UsageEvent.created_at >= since)
        .group_by(day_col)
        .all()
    )
    trend_map = {str(row[0]): (int(row[1]), int(row[2])) for row in trend_rows}
    trend = []
    for i in range(days):
        day = (today_start + timedelta(days=i - (days - 1))).date()
        day_str = day.isoformat()
        views, active_users = trend_map.get(day_str, (0, 0))
        trend.append(TrendPoint(date=day_str, views=views, active_users=active_users))

    cnt = func.count(UsageEvent.id)
    tp_rows = (
        db.query(UsageEvent.path, func.max(UsageEvent.title), cnt.label("c"))
        .filter(UsageEvent.created_at >= since)
        .group_by(UsageEvent.path)
        .order_by(cnt.desc())
        .limit(12)
        .all()
    )
    top_pages = [TopPage(path=row[0], title=row[1], views=int(row[2])) for row in tp_rows]

    pp_rows = (
        db.query(UsageEvent.user_id, UsageEvent.path, func.count(UsageEvent.id))
        .filter(UsageEvent.created_at >= since)
        .group_by(UsageEvent.user_id, UsageEvent.path)
        .all()
    )
    top_path_by_user: dict = {}
    best_count: dict = {}
    for user_id, path, count in pp_rows:
        count = int(count)
        if user_id not in best_count or count > best_count[user_id]:
            best_count[user_id] = count
            top_path_by_user[user_id] = path

    ua_rows = (
        db.query(
            UsageEvent.user_id,
            func.max(UsageEvent.username),
            cnt.label("c"),
            func.count(func.distinct(func.date(UsageEvent.created_at))),
            func.max(UsageEvent.created_at),
        )
        .filter(UsageEvent.created_at >= since)
        .group_by(UsageEvent.user_id)
        .order_by(cnt.desc())
        .limit(50)
        .all()
    )
    user_activity = []
    for user_id, username, count, active_days, last_active in ua_rows:
        user_activity.append(
            UserActivityRow(
                user_id=user_id,
                username=username,
                views=int(count),
                active_days=int(active_days),
                last_active=last_active.isoformat() if last_active else None,
                top_path=top_path_by_user.get(user_id),
            )
        )

    return UsageSummary(
        days=days,
        kpi=kpi,
        trend=trend,
        top_pages=top_pages,
        user_activity=user_activity,
    )


@router.get("/users/{user_id}/detail", response_model=UsageUserDetail)
def usage_user_detail(
    user_id: int,
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    now, since = _window_bounds(days)
    base = db.query(UsageEvent).filter(
        UsageEvent.user_id == user_id,
        UsageEvent.created_at >= since,
    )
    cnt = func.count(UsageEvent.id)
    views = base.with_entities(cnt).scalar() or 0
    active_days = (
        base.with_entities(func.count(func.distinct(func.date(UsageEvent.created_at)))).scalar()
        or 0
    )
    page_count = base.with_entities(func.count(func.distinct(UsageEvent.path))).scalar() or 0
    last_active = base.with_entities(func.max(UsageEvent.created_at)).scalar()
    username = (
        base.with_entities(func.max(UsageEvent.username)).scalar()
        or db.query(User.full_name).filter(User.id == user_id).scalar()
        or db.query(User.username).filter(User.id == user_id).scalar()
    )

    day_col = func.date(UsageEvent.created_at)
    trend_rows = (
        db.query(day_col.label("d"), cnt)
        .filter(UsageEvent.user_id == user_id, UsageEvent.created_at >= since)
        .group_by(day_col)
        .all()
    )
    top_rows = (
        db.query(UsageEvent.path, func.max(UsageEvent.title), cnt.label("c"))
        .filter(UsageEvent.user_id == user_id, UsageEvent.created_at >= since)
        .group_by(UsageEvent.path)
        .order_by(cnt.desc(), func.max(UsageEvent.created_at).desc())
        .limit(20)
        .all()
    )
    recent = (
        base.order_by(UsageEvent.created_at.desc(), UsageEvent.id.desc())
        .limit(50)
        .all()
    )

    return UsageUserDetail(
        days=days,
        user=UserIdentity(user_id=user_id, username=username),
        kpi=UserDetailKpi(
            views=int(views),
            active_days=int(active_days),
            last_active=last_active.isoformat() if last_active else None,
            page_count=int(page_count),
        ),
        trend=_fill_user_trend(days, since, trend_rows),
        top_pages=[TopPage(path=row[0], title=row[1], views=int(row[2])) for row in top_rows],
        recent_events=[_event_row(ev) for ev in recent],
    )


@router.get("/pages/detail", response_model=UsagePageDetail)
def usage_page_detail(
    path: str = Query(..., min_length=1),
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    page_path = (path or "").strip()[:255]
    if not page_path:
        raise HTTPException(400, "path 不能为空")

    now, since = _window_bounds(days)
    base = db.query(UsageEvent).filter(
        UsageEvent.path == page_path,
        UsageEvent.created_at >= since,
    )
    cnt = func.count(UsageEvent.id)
    views = base.with_entities(cnt).scalar() or 0
    active_users = base.with_entities(func.count(func.distinct(UsageEvent.user_id))).scalar() or 0
    active_days = (
        base.with_entities(func.count(func.distinct(func.date(UsageEvent.created_at)))).scalar()
        or 0
    )
    last_active = base.with_entities(func.max(UsageEvent.created_at)).scalar()
    latest = base.order_by(UsageEvent.created_at.desc(), UsageEvent.id.desc()).first()

    day_col = func.date(UsageEvent.created_at)
    trend_rows = (
        db.query(day_col.label("d"), cnt, func.count(func.distinct(UsageEvent.user_id)))
        .filter(UsageEvent.path == page_path, UsageEvent.created_at >= since)
        .group_by(day_col)
        .all()
    )
    top_user_rows = (
        db.query(
            UsageEvent.user_id,
            func.max(UsageEvent.username),
            cnt.label("c"),
            func.max(UsageEvent.created_at),
        )
        .filter(UsageEvent.path == page_path, UsageEvent.created_at >= since)
        .group_by(UsageEvent.user_id)
        .order_by(cnt.desc(), func.max(UsageEvent.created_at).desc())
        .limit(50)
        .all()
    )
    recent = (
        base.order_by(UsageEvent.created_at.desc(), UsageEvent.id.desc())
        .limit(50)
        .all()
    )

    return UsagePageDetail(
        days=days,
        page=PageIdentity(path=page_path, title=latest.title if latest else None),
        kpi=PageDetailKpi(
            views=int(views),
            active_users=int(active_users),
            last_active=last_active.isoformat() if last_active else None,
            active_days=int(active_days),
        ),
        trend=_fill_page_trend(days, since, trend_rows),
        top_users=[
            TopUser(
                user_id=row[0],
                username=row[1],
                views=int(row[2]),
                last_active=row[3].isoformat() if row[3] else None,
            )
            for row in top_user_rows
        ],
        recent_events=[_event_row(ev) for ev in recent],
    )


@router.get("/me/frequent-shortcuts", response_model=list[FrequentShortcut])
def my_frequent_shortcuts(
    days: int = Query(30, ge=1, le=90),
    limit: int = Query(8, ge=1, le=12),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    now, since = _window_bounds(days)
    cnt = func.count(UsageEvent.id)
    rows = (
        db.query(UsageEvent.path, cnt.label("c"), func.max(UsageEvent.created_at))
        .filter(UsageEvent.user_id == user.id, UsageEvent.created_at >= since)
        .group_by(UsageEvent.path)
        .all()
    )
    path_stats = {
        row[0]: {"views": int(row[1]), "last_visited": row[2]}
        for row in rows
        if row[0]
    }
    if not path_stats:
        return []

    candidates: list[FrequentShortcut] = []

    tools = (
        db.query(Tool)
        .options(selectinload(Tool.departments), selectinload(Tool.users))
        .filter(Tool.open_mode == "internal", Tool.route.in_(path_stats.keys()))
        .all()
    )
    for tool in tools:
        if not tool.route or not user_can_see(user, tool.departments, tool.users):
            continue
        stat = path_stats[tool.route]
        candidates.append(
            FrequentShortcut(
                type="tool",
                id=tool.id,
                name=tool.name,
                icon=tool.icon,
                route=tool.route,
                views=stat["views"],
                last_visited=stat["last_visited"].isoformat() if stat["last_visited"] else None,
            )
        )

    candidates.sort(key=lambda item: (item.views, item.last_visited or ""), reverse=True)
    return candidates[:limit]
