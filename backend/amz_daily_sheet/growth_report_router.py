"""增长结果只读页面：菜单与店铺双重授权，不返回跨店卡片或原始取数配置。"""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from stores.acl import get_user_visible_stores
from .growth_models import ListingGrowthDelivery, ListingGrowthShop
from .growth_rules import periods
from .models import AmzDailySheetShop
from .weekly_rules import CN_TZ

router = APIRouter(prefix="/growth-reports", dependencies=[Depends(require_menu("listing_growth"))])


def scoped_query(db, user):
    query = db.query(ListingGrowthShop)
    if not is_admin(user):
        query = query.filter(ListingGrowthShop.shop.in_([s.name for s in get_user_visible_stores(user, db)]))
    return query


def period(run_date):
    first, split, end = periods(run_date)
    return {"run_date": str(run_date), "previous_start": str(first), "previous_end": str(split - timedelta(days=1)),
            "current_start": str(split), "current_end": str(end - timedelta(days=1))}


def timestamp(value):
    
    return value.isoformat() + "Z" if value else None


def deliveries_for(db, rows):
    return db.query(ListingGrowthDelivery).filter(
        ListingGrowthDelivery.run_date.in_({r.run_date for r in rows})).order_by(ListingGrowthDelivery.part).all()


def rank_view(item):
    ranking = item.get("ranking") or {}
    ranks = [{key: rank[key] for key in ("kind", "category", "value")} for rank in ranking.get("ranks", [])
             if rank.get("kind") in ("大类", "子类")]
    missing = [kind for kind in ("大类", "子类") if kind not in {r["kind"] for r in ranks}]
    return {"ranks": ranks, "as_of": ranking.get("asOf"), "complete": not missing,
            "reason": (ranking.get("reason") or f"Amazon 未返回{'、'.join(missing)}排名") if missing else ""}


def serialize(row, deliveries, *, detail=False):
    result = row.result or {}
    alerts = result.get("alerts", [])
    records = [d for d in deliveries if d.run_date == row.run_date and row.shop in d.shops]
    rank_complete = sum(rank_view(item)["complete"] for item in alerts)
    status, message = "collecting", "本次扫描尚未完成"
    if row.problem or row.status == "failed":
        status, message = "blocked", row.problem or "本店取数失败，请检查数据源与店铺配置"
    elif row.status == "complete":
        status, message = ("ready", "扫描完成，尚无发送记录") if alerts else ("no_alerts", "未命中翻倍条件，不发送消息")
    if records:
        states = {d.status for d in records}
        if states == {"sent"}:
            status, message = "sent", "雅典娜已发送并回读核验成功"
        elif states & {"unknown", "sending"}:
            status, message = "unknown", "发送结果尚未确认，不会自动重发，请核对发送记录"
        elif "rejected" in states:
            status, message = "blocked", "发送被阻止，请查看发送记录原因"
        elif "verify_pending" in states:
            status, message = "verify_pending", "已取得消息编号，等待回读核验；不会重复发送"
        else:
            status, message = "pending_send", "卡片已生成，等待发送"
    route = result.get("route") or {}
    value = {"id": row.id, "shop": row.shop, **period(row.run_date),
             "person": records[-1].person if records else route.get("person") or "未匹配运营",
             "market": route.get("market") or "", "status": status, "message": message,
             "checked_count": result.get("checked_count"),
             "alert_count": len(alerts) if row.status == "complete" else None,
             "rank_complete_count": rank_complete, "rank_missing_count": len(alerts) - rank_complete,
             "updated_at": timestamp(max([row.updated_at] + [d.updated_at for d in records]))}
    if detail:
        value.update(
            alerts=[{**{key: a[key] for key in ("asin", "previous_units", "units", "multiple", "increase")},
                     "ranking": rank_view(a)} for a in sorted(alerts, key=lambda a: (-a["increase"], -a["units"], a["asin"]))],
            missing_days=result.get("missing_days", []), verified_zero_days=result.get("verified_zero_days", []),
            invalid_asins=result.get("invalid_asins", []), problem=row.problem,
            deliveries=[{"part": d.part, "person": d.person, "status": d.status, "message_id": d.message_id,
                         "problem": d.problem, "updated_at": timestamp(d.updated_at)} for d in records],
        )
    return value


@router.get("/meta")
def meta(user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    query = scoped_query(db, user)
    dates = {day for day, in query.with_entities(ListingGrowthShop.run_date).distinct()}
    today = datetime.now(CN_TZ).date()
    latest_friday = today - timedelta(days=(today.weekday() - 4) % 7)
    default_date = max(dates) if dates else latest_friday
    dates.add(latest_friday)
    visible = None if is_admin(user) else {s.name for s in get_user_visible_stores(user, db)}
    names = {r.shop_name for r in db.query(AmzDailySheetShop).filter_by(enabled=True)
             if visible is None or r.shop_name in visible}
    people = {}
    for name, person in query.with_entities(ListingGrowthShop.shop,
            ListingGrowthShop.result["route"]["person"].as_string()).order_by(ListingGrowthShop.run_date.desc()):
        names.add(name)
        people.setdefault(name, person or "未匹配运营")
    return {"default_run_date": str(default_date), "periods": [period(day) for day in sorted(dates, reverse=True)],
            "shops": [{"shop": name, "person": people.get(name, "未匹配运营")} for name in sorted(names)]}


@router.get("")
def reports(run_date: date | None = None, shop: str | None = None,
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    query = scoped_query(db, user)
    if run_date:
        if run_date.weekday() != 4:
            raise HTTPException(422, "推送日期须为周五")
        query = query.filter_by(run_date=run_date)
    if shop:
        query = query.filter_by(shop=shop)
    total = query.count()
    rows = query.order_by(ListingGrowthShop.run_date.desc(), ListingGrowthShop.shop).offset((page - 1) * size).limit(size).all()
    deliveries = deliveries_for(db, rows)
    return {"total": total, "items": [serialize(row, deliveries) for row in rows]}


@router.get("/{report_id}")
def report(report_id: int, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = scoped_query(db, user).filter_by(id=report_id).first()
    if row is None:
        raise HTTPException(404, "增长结果不存在或无店铺访问权限")
    return serialize(row, deliveries_for(db, [row]), detail=True)
