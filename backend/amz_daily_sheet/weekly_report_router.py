"""周报页面只读投影；按店铺授权过滤，不暴露整张跨店飞书卡片或原表路径。"""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from stores.acl import get_user_visible_stores
from .models import AmzDailySheetShop
from .weekly_cards import advice
from .weekly_models import WeeklyListingDelivery, WeeklyListingShop, WeeklyListingTraffic
from .weekly_rules import CN_TZ, previous_week

menu_access = require_menu("listing_weekly")
router = APIRouter(prefix="/weekly-reports", dependencies=[Depends(menu_access)])


def scoped_query(db, user):
    query = db.query(WeeklyListingShop)
    if not is_admin(user):
        query = query.filter(WeeklyListingShop.shop.in_([s.name for s in get_user_visible_stores(user, db)]))
    return query


def period(start):
    return {"week_start": str(start), "week_end": str(start + timedelta(days=6)),
            "baseline_start": str(start - timedelta(days=7)), "baseline_end": str(start - timedelta(days=1))}


def timestamp(value):
    
    return value.isoformat() + "Z" if value else None


def context(db, rows):
    weeks = {r.week_start for r in rows}
    names = {name for r in rows for name in (r.result or {}).get("traffic_shops", [r.shop])}
    traffic = {(r.shop, r.week_start): r for r in db.query(WeeklyListingTraffic).filter(
        WeeklyListingTraffic.shop.in_(names),
        WeeklyListingTraffic.week_start.in_(weeks | {w - timedelta(days=7) for w in weeks})).all()}
    deliveries = db.query(WeeklyListingDelivery).filter(WeeklyListingDelivery.week_start.in_(weeks)).all()
    return traffic, deliveries


def coverage(row, traffic):
    values = []
    for shop in (row.result or {}).get("traffic_shops", [row.shop]):
        for first in (row.week_start - timedelta(days=7), row.week_start):
            source = traffic.get((shop, first))
            values.append({"shop": shop, "week_start": str(first), "week_end": str(first + timedelta(days=6)),
                           "status": source.status if source else "missing",
                           "problem": source.problem if source else "尚未取得该周报表",
                           "next_attempt_at": timestamp(source.next_attempt_at) if source and source.status not in ("complete", "blocked") else None})
    return values


def serialize(row, traffic, deliveries, *, detail=False):
    result = row.result or {}
    records = sorted((d for d in deliveries if d.week_start == row.week_start and row.shop in (d.shops or [])),
                     key=lambda d: (d.updated_at, d.part))
    reports = coverage(row, traffic)
    complete = bool(reports and all(x["status"] == "complete" for x in reports)
                    and result.get("reports_complete") is not False)
    alerts, gaps = result.get("alerts", []), result.get("traffic_gaps", [])
    checked, comparable = result.get("checked_count"), result.get("comparable_count")
    status, message = "collecting", "正在读取单量表及销量，尚未完成分析"
    if row.problem or row.status == "blocked":
        status, message = "blocked", row.problem or "店铺配置需要处理"
    elif result.get("missing_days") or not complete or result.get("reports_complete") is False:
        status, message = "waiting", "销量或完整两周访客报表未齐，暂不发送，等待后台重试"
        if any(r["status"] == "blocked" for r in reports):
            status, message = "blocked", "访客报表获取受阻，请查看报表原因"
    elif checked and not comparable:
        status, message = "waiting", "主力Listing均无可比访客明细，未发送缺数卡片"
    elif result.get("analysis_complete"):
        status, message = ("ready", "分析已完成，待同运营店铺齐备后合并发送") if alerts else (
            "no_alerts", "已完成核查，未发现可发送异常" + ("；个别ASIN缺明细，见详情" if gaps else "，不发送消息"))
    if records:
        states = {d.status for d in records}
        if states == {"sent"}:
            status, message = "sent", "飞书已发送并回读核验成功"
        elif states & {"unknown", "sending"}:
            status, message = "unknown", "发送结果尚未确认，禁止自动重发，请核对消息记录"
        elif "rejected" in states:
            status, message = "blocked", "发送被阻止，请查看发送记录原因"
        elif "verify_pending" in states:
            status, message = "verify_pending", "已取得消息编号，等待回读核验；不会重复发送"
        else:
            status, message = "pending_send", "卡片已生成，等待发送"
    updated = max([row.updated_at] + [d.updated_at for d in records])
    value = {"id": row.id, "shop": row.shop, **period(row.week_start),
             "person": (result.get("route") or {}).get("person") or "未匹配运营",
             "status": status, "message": message, "checked_count": checked,
             "comparable_count": comparable, "alert_count": len(alerts) if result.get("analysis_complete") else None,
             "gap_count": len(gaps), "reports_complete": complete, "updated_at": timestamp(updated)}
    if detail:
        alert_keys = ("asin", "flags", "units", "previous_units", "sessions", "previous_sessions",
                      "unit_session_pct", "previous_unit_session_pct", "sorftime")
        value.update(
            alerts=[{**{k: a[k] for k in alert_keys if k in a}, "advice": advice(a)} for a in alerts],
            traffic_gaps=gaps, missing_days=result.get("missing_days", []), traffic=reports,
            sales_scope=result.get("sales_scope"), problem=row.problem,
            deliveries=[{"part": d.part, "person": d.person, "status": d.status,
                         "message_id": d.message_id, "problem": d.problem, "updated_at": timestamp(d.updated_at)} for d in records],
        )
    return value


@router.get("/meta")
def meta(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    query = scoped_query(db, user)
    weeks = {first for first, in query.with_entities(WeeklyListingShop.week_start).distinct()}
    current = previous_week(datetime.now(CN_TZ))
    weeks.add(current)
    configs = db.query(AmzDailySheetShop).filter_by(enabled=True).all()
    visible = None if is_admin(user) else {s.name for s in get_user_visible_stores(user, db)}
    names = {r.shop_name for r in configs if visible is None or r.shop_name in visible}
    names.update(name for name, in query.with_entities(WeeklyListingShop.shop).distinct())
    
    people = {}
    for row in query.order_by(WeeklyListingShop.week_start.desc()).all():
        people.setdefault(row.shop, (row.result or {}).get("route", {}).get("person") or "尚未匹配运营")
    return {"admin": is_admin(user), "default_week": str(current),
            "weeks": [period(w) for w in sorted(weeks, reverse=True)],
            "shops": [{"shop": n, "person": people.get(n, "尚未匹配运营")} for n in sorted(names)]}


@router.get("/settings", dependencies=[Depends(require_admin)])
def settings(db: Session = Depends(get_db)):
    from scheduler_admin.service import list_scheduler_jobs, scheduler_summary
    from .weekly_jobs import SCAN_JOB, NOTIFY_JOB, RETRY_JOB
    from .weekly_test_run import JOB_ID
    ids = {SCAN_JOB, NOTIFY_JOB, RETRY_JOB, JOB_ID}
    return {"scheduler": scheduler_summary(db),
            "jobs": [j for j in list_scheduler_jobs(db) if j["definition"]["job_id"] in ids]}


@router.get("")
def reports(week_start: date | None = None, shop: str | None = None,
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    query = scoped_query(db, user)
    if week_start:
        if week_start.weekday() != 0:
            raise HTTPException(422, "监测周须从周一开始")
        query = query.filter_by(week_start=week_start)
    if shop:
        query = query.filter_by(shop=shop)
    total = query.count()
    rows = query.order_by(WeeklyListingShop.week_start.desc(), WeeklyListingShop.shop).offset((page - 1) * size).limit(size).all()
    traffic, deliveries = context(db, rows)
    return {"total": total, "items": [serialize(r, traffic, deliveries) for r in rows]}


@router.get("/{report_id}")
def report(report_id: int, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = scoped_query(db, user).filter_by(id=report_id).first()
    if row is None:
        raise HTTPException(404, "周报不存在或无店铺访问权限")
    traffic, deliveries = context(db, [row])
    return serialize(row, traffic, deliveries, detail=True)
