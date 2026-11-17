"""周二08:15扫描，08:45通知；未齐后台等待，按周/运营只发一张翻页卡片。"""
import asyncio
import os
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import text

from .weekly_models import WeeklyListingDelivery, WeeklyListingShop, WeeklyListingTraffic, utcnow
from .weekly_rules import CN_TZ, analyze, candidates, previous_week, week_closed
from .weekly_rules import AMAZON_MARKETS
from .weekly_sources import directory, known_days, load_shop, traffic_auth
from .weekly_traffic import TrafficGateway, advance, comparable, missing_traffic

SCAN_JOB = "amz_listing_weekly_scan"
NOTIFY_JOB = "amz_listing_weekly_notify"
RETRY_JOB = "amz_listing_weekly_retry"


def in_window(now, stage):
    local = now.astimezone(CN_TZ)
    minutes = local.hour * 60 + local.minute
    return local.weekday() == 1 and (
        495 <= minutes < 520 if stage == "scan" else 525 <= minutes < 550)


@contextmanager
def task_lock(engine, key):
    if engine.dialect.name != "postgresql":
        yield True
        return
    with engine.connect() as conn:
        acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar())
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                conn.commit()


def configs(db):
    from .models import AmzDailySheetShop
    return [{key: getattr(s, key) for key in (
        "shop_name", "operator_name", "folder_override", "sheet_name", "file_pattern",
        "sales_scope", "earliest_run_at")} for s in db.query(AmzDailySheetShop).filter(
        AmzDailySheetShop.enabled.is_(True)).order_by(AmzDailySheetShop.sort_order, AmzDailySheetShop.id)]


def prepare(db, conn, start, *, only_shops=None):
    shops = configs(db)
    if only_shops is not None:
        shops = [s for s in shops if s["shop_name"] in only_shops]
    all_names = [s["shop_name"] for s in shops]
    scopes = {}
    for s in shops:
        name = s["shop_name"]
        if s["sales_scope"] == "pan_eu":
            prefix = name.split("-", 1)[0]
            names = conn.execute(text(
                "SELECT Shop_Name FROM amz_shop_list WHERE Shop_Name LIKE :pattern AND Shop_Name <> :uk"
            ), {"pattern": prefix + "-%", "uk": prefix + "-UK"}).scalars().all()
            scopes[name] = sorted(set(names) | {name})
            all_names.extend(scopes[name])
        else:
            scopes[name] = [name]
    routes = directory(conn, all_names)
    auths = {}
    for name, route in routes.items():
        
        if not route.get("market") or str(route.get("Store_status") or "").strip() != "正常":
            continue
        auth = traffic_auth(conn, name, route["marketplace_id"])
        if auth:
            auths[name] = auth  
    for shop in shops:
        name = shop["shop_name"]
        row = db.query(WeeklyListingShop).filter_by(week_start=start, shop=name).one_or_none()
        if row is None:
            row = WeeklyListingShop(week_start=start, shop=name)
            db.add(row)
        route = routes[name]
        public_route = {key: str(route.get(key) or "") for key in ("shop", "sid", "person", "user_id", "market", "marketplace_id")}
        row.result = {**(row.result or {}), "route": public_route, "traffic_shops": scopes[name]}
        if route.get("problem"):
            row.problem, row.status = route["problem"], "blocked"
        else:
            if row.status == "blocked":
                row.status = "pending"
            row.problem = None
    for name, auth in auths.items():
        for first in (start - timedelta(days=7), start):
            row = db.query(WeeklyListingTraffic).filter_by(week_start=first, shop=name).one_or_none()
            if row is None:
                db.add(WeeklyListingTraffic(week_start=first, shop=name,
                    seller_id=auth["seller_id"], marketplace_id=auth["marketplace_id"]))
    db.commit()
    return shops, routes, auths


def collect_one(factory, config, start, now, *, deferred=False):
    
    with factory(expire_on_commit=False) as db:
        row = db.query(WeeklyListingShop).filter_by(week_start=start, shop=config["shop_name"]).one()
        if row.status != "pending":
            return
        result = dict(row.result)
        known = known_days(db, row.shop, start)
    problem = None
    try:
        result.update(load_shop(config, result["route"], start, now, known,
                                members=result.get("members")))
        result.pop("alerts", None)
        result.pop("traffic_problem", None)
        result["analysis_complete"] = False
    except Exception:
        problem = "单量表或销量暂不可读取，系统将重试"
    if not deferred and not in_window(datetime.now(CN_TZ), "scan"):
        return
    with factory(expire_on_commit=False) as db:
        row = db.query(WeeklyListingShop).filter_by(week_start=start, shop=config["shop_name"]).one()
        row.problem = problem
        if not problem:
            row.result = result
            row.status = "pending" if result["missing_days"] else "ready"
        row.updated_at = utcnow()
        db.commit()


async def collect_source(factory, business_engine, config, start, auths, slots):
    def collect_and_analyze():
        collect_one(factory, config, start, datetime.now(CN_TZ))
        with factory(expire_on_commit=False) as db, business_engine.connect() as conn:
            finish_results(db, conn, start, auths, shops=[config["shop_name"]])
    while in_window(datetime.now(CN_TZ), "scan"):
        async with slots:
            await asyncio.to_thread(collect_and_analyze)
        with factory() as db:
            row = db.query(WeeklyListingShop).filter_by(week_start=start, shop=config["shop_name"]).one()
            if row.status != "pending":
                return
        await asyncio.sleep(300)


async def scan_batch(factory, auths, start, gateway, now):
    api_slots, seller_slots = asyncio.Semaphore(4), {}
    async def traffic(name, auth, first):
        async with api_slots, seller_slots.setdefault(auth["seller_id"], asyncio.Lock()):
            if not week_closed(now, AMAZON_MARKETS.get(auth["marketplace_id"]), first):
                return
            with factory(expire_on_commit=False) as db:
                row = db.query(WeeklyListingTraffic).filter_by(week_start=first, shop=name).one()
                await advance(db, row, auth, gateway, utcnow())
    await asyncio.gather(*(traffic(name, auth, first) for name, auth in auths.items()
                           for first in (start - timedelta(days=7), start)))


def finish_results(db, conn, start, auths, *, shops=None):
    from restock_board.market_keywords import load_keywords
    query = db.query(WeeklyListingShop).filter_by(week_start=start)
    if shops is not None:
        query = query.filter(WeeklyListingShop.shop.in_(shops))
    rows = query.order_by(WeeklyListingShop.shop).all()
    scopes = {shop for row in rows for shop in (row.result or {}).get("traffic_shops", [])}
    cache = {(x.shop, x.week_start): x for x in db.query(WeeklyListingTraffic).filter(
        WeeklyListingTraffic.week_start.in_([start - timedelta(days=7), start]),
        WeeklyListingTraffic.shop.in_(scopes)).all()}
    for row in rows:
        if row.status == "blocked" or not (row.result or {}).get("members"):
            continue
        result = dict(row.result)
        pairs = []
        for shop in result["traffic_shops"]:
            old, new = cache.get((shop, start - timedelta(days=7))), cache.get((shop, start))
            auth = auths.get(shop)
            def usable(value):
                return (value is not None and auth is not None and value.status == "complete"
                        and value.seller_id == auth["seller_id"] and value.marketplace_id == auth["marketplace_id"])
            pairs.append((old.metrics if usable(old) else None, new.metrics if usable(new) else None))
        traffic = comparable(pairs, result["members"])
        closed = week_closed(datetime.now(CN_TZ), result["route"]["market"], start)
        if not closed:
            traffic = {}
        result["alerts"] = analyze(result["members"], result["daily"], start,
                                   missing=result["missing_days"], traffic=traffic)
        checked = candidates(result["members"], result["daily"], start)
        result["traffic_gaps"] = missing_traffic(pairs, result["traffic_shops"], checked, start)
        result["checked_count"] = len(checked)
        result["comparable_count"] = sum(a in traffic for a in checked)
        result["traffic_problem"] = "" if closed else "站点监测周尚未结束，本次不判断周访客/转化变化"
        for item in result["alerts"]:
            try:
                data = load_keywords(conn, item["asin"], shop=row.shop)
                item["sorftime"] = {k: data[k] for k in ("available", "market", "fetchedAt")}
                item["sorftime"]["keywords"] = data["keywords"][:2]
            except Exception:
                item["sorftime"] = {"available": False}
        result["analysis_complete"] = True
        result["reports_complete"] = bool(closed and pairs and all(old is not None and new is not None for old, new in pairs))
        
        db.query(WeeklyListingShop).filter(
            WeeklyListingShop.id == row.id, WeeklyListingShop.updated_at == row.updated_at
        ).update({"result": result, "updated_at": utcnow()}, synchronize_session=False)
    db.commit()
    return rows


async def scan():
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    now = datetime.now(CN_TZ)
    if not in_window(now, "scan"):
        return {"skipped": "outside Tuesday morning"}
    import database as database
    from .service import get_business_engine
    start = previous_week(now)
    with task_lock(database.engine, 71241011) as acquired:
        if not acquired:
            return {"skipped": "another scanner"}
        with database.SessionLocal(expire_on_commit=False) as db, get_business_engine().connect() as conn:
            shops, _, auths = prepare(db, conn, start)
        slots = asyncio.Semaphore(3)
        sources = [asyncio.create_task(collect_source(database.SessionLocal, get_business_engine(),
                    shop, start, auths, slots)) for shop in shops]
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
                gateway = TrafficGateway(http)
                while in_window(datetime.now(CN_TZ), "scan"):
                    current = datetime.now(CN_TZ)
                    remaining = (current.replace(hour=8, minute=40, second=0, microsecond=0) - current).total_seconds()
                    try:
                        await asyncio.wait_for(scan_batch(database.SessionLocal, auths, start, gateway, current),
                                               timeout=max(1, remaining))
                    except asyncio.TimeoutError:
                        break
                    with database.SessionLocal(expire_on_commit=False) as db, get_business_engine().connect() as conn:
                        finish_results(db, conn, start, auths)
                        source_pending = db.query(WeeklyListingShop).filter_by(week_start=start, status="pending").count()
                        api_pending = db.query(WeeklyListingTraffic).filter(
                            WeeklyListingTraffic.week_start.in_([start - timedelta(days=7), start]),
                            WeeklyListingTraffic.status.in_(["new", "creating", "requested"]),
                            WeeklyListingTraffic.shop.in_(list(auths))).count()
                    if not source_pending and not api_pending and all(task.done() for task in sources):
                        break
                    await asyncio.sleep(60)
        finally:
            for task in sources:
                task.cancel()
            await asyncio.gather(*sources, return_exceptions=True)
        with database.SessionLocal(expire_on_commit=False) as db:
            rows = db.query(WeeklyListingShop).filter_by(week_start=start).all()
            results = [{"shop": r.shop, "status": r.status, "problem": r.problem, **r.result} for r in rows]
        waiting = sum(r.status != "blocked" and not ready_to_send({**r.result, "problem": r.problem}) for r in rows)
        return {"summary": f"上周{start}：扫描{len(rows)}店，异常{sum(len(r.result.get('alerts', [])) for r in rows)}条，等待数据{waiting}店",
                "waiting": waiting,
                "week_start": start.isoformat(), "results": results,
                "failed": sum(bool(r.problem) for r in rows)}


def ready_to_send(result):
    return (not result.get("problem") and result.get("analysis_complete")
            and not result.get("missing_days") and result.get("reports_complete")
            and (not result.get("checked_count") or result.get("comparable_count", 0) > 0))


def plan_deliveries(db, conn, start, portal_url):
    """运营名下全部店铺就绪后冻结一张卡；未就绪只记日志，已冻结的不再生成。"""
    from .weekly_cards import build_cards
    shop_configs = configs(db)
    names = [s["shop_name"] for s in shop_configs]
    live = directory(conn, names)
    rows = {r.shop: r for r in db.query(WeeklyListingShop).filter_by(week_start=start).all()}
    groups, problems = {}, []
    for name in names:
        route = live[name]
        if route.get("problem"):
            problems.append({"shop": name, "problem": route["problem"]})
            continue
        row = rows.get(name)
        result = {"shop": name, **(row.result if row else {}), "route": route}
        if row is None or row.problem:
            result["problem"] = row.problem if row else "该店本周巡检尚未完成"
        elif not result.get("members") or not result.get("analysis_complete"):
            result["problem"] = "该店本周巡检尚未完成"
        groups.setdefault(route["user_id"], {"person": route["person"], "results": []})["results"].append(result)
    for user_id, group in groups.items():
        if db.query(WeeklyListingDelivery).filter_by(week_start=start, user_id=user_id).first():
            continue
        waiting = [r for r in group["results"] if not ready_to_send(r)]
        if waiting:
            problems.extend({"shop": r["shop"], "waiting": True,
                             "problem": r.get("problem") or "销量或完整两周访客尚未到齐，等待后台重试"} for r in waiting)
            continue
        try:
            cards = build_cards(group["person"], start, group["results"], portal_url)
        except ValueError as exc:
            problems.append({"person": group["person"], "problem": str(exc)})
            continue
        for part, card in enumerate(cards, 1):
            row = WeeklyListingDelivery(week_start=start, user_id=user_id, person=group["person"], part=part,
                shops=[x["shop"] for x in group["results"]], card=card,
                request_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, f"portal:listing-weekly:{start}:{user_id}:{part}")))
            db.add(row)
    db.commit()
    return problems


async def notify():
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    if not in_window(datetime.now(CN_TZ), "notify"):
        return {"skipped": "outside Tuesday morning"}
    return await notify_week(previous_week(datetime.now(CN_TZ)), lambda: in_window(datetime.now(CN_TZ), "notify"))


async def notify_week(start, allowed):
    import database as database
    from config import config
    from .service import get_business_engine
    from .weekly_delivery import DeliveryError, ListingSender, deliver
    with task_lock(database.engine, 71241012) as acquired:
        if not acquired:
            return {"skipped": "another notifier"}
        with database.SessionLocal(expire_on_commit=False) as db, get_business_engine().connect() as conn:
            problems = plan_deliveries(db, conn, start, (config.get("app") or {}).get("portal_base_url", ""))
            has_pending = db.query(WeeklyListingDelivery).filter(
                WeeklyListingDelivery.week_start == start,
                WeeklyListingDelivery.status.in_(["pending", "sending", "verify_pending"])).first() is not None
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            sender = ListingSender(http)
            identity_problem = None
            for attempt in range(3 if has_pending else 0):
                if not allowed():
                    break
                try:
                    await sender.identify()  
                    identity_problem = None
                except DeliveryError as exc:
                    identity_problem = str(exc)
                    if exc.retry and attempt < 2:
                        await asyncio.sleep(60 * (attempt + 1))
                        continue
                    break
                with database.SessionLocal(expire_on_commit=False) as db:
                    pending = db.query(WeeklyListingDelivery).filter_by(week_start=start).order_by(
                        WeeklyListingDelivery.user_id, WeeklyListingDelivery.part).all()
                    for row in pending:
                        if not allowed():
                            break
                        if row.status in ("sent", "unknown", "rejected"):
                            continue
                        if row.status == "pending" and row.card.get("schema") != "2.0":
                            row.status, row.problem = "rejected", "旧版缺数或分片卡片禁止继续发送"
                            db.commit()
                            continue
                        enabled_names = {s["shop_name"] for s in configs(db)}
                        if not set(row.shops) <= enabled_names:
                            row.status, row.problem = "rejected", "店铺已停用，停止发送"
                            db.commit()
                            continue
                        with get_business_engine().connect() as conn:
                            live = directory(conn, row.shops)
                        if any(x.get("problem") or x.get("user_id") != row.user_id or x.get("person") != row.person
                               for x in live.values()):
                            row.problem = "发送前运营映射变化或不唯一，本卡片停止发送"
                            db.commit()
                            continue
                        await deliver(db, row, sender)
                        row.updated_at = utcnow()
                        db.commit()
                    remains = any(r.status in ("pending", "verify_pending") for r in pending)
                if not remains:
                    break
                if attempt < 2:
                    await asyncio.sleep(60 * (attempt + 1))
        if identity_problem:
            problems.append({"problem": identity_problem})
        with database.SessionLocal(expire_on_commit=False) as db:
            rows = db.query(WeeklyListingDelivery).filter_by(week_start=start).all()
            results = [{"person": r.person, "user_id": r.user_id, "shops": r.shops, "part": r.part,
                        "status": r.status, "message_id": r.message_id, "problem": r.problem,
                        "card": r.card} for r in rows]
        confirmed = sum(r.status in ("sent", "verify_pending") and bool(r.message_id) for r in rows)
        return {"summary": f"周异常提醒：确认发送{confirmed}/{len(rows)}张卡片，等待数据{sum(bool(p.get('waiting')) for p in problems)}店，其他问题{sum(not p.get('waiting') for p in problems)}处",
                "week_start": start.isoformat(), "results": results, "problems": problems,
                "waiting": sum(bool(p.get("waiting")) for p in problems),
                "failed": sum(not p.get("waiting") for p in problems) + sum(r.status not in ("sent", "verify_pending") for r in rows)}


def refresh_missing_details(db, start, shops, now):
    """主力ASIN全部缺明细时，三小时后重新获取已完成的旧报表，避免永久等待旧缓存。"""
    targets = set()
    for row in db.query(WeeklyListingShop).filter(
            WeeklyListingShop.week_start == start, WeeklyListingShop.shop.in_(shops)):
        result = row.result or {}
        if not result.get("reports_complete") or not result.get("checked_count") or result.get("comparable_count"):
            continue
        targets.update((p["shop"], p["week_start"]) for gap in result.get("traffic_gaps", []) for p in gap["periods"])
    for shop, first in targets:
        row = db.query(WeeklyListingTraffic).filter_by(shop=shop, week_start=date.fromisoformat(first)).one_or_none()
        if row and row.status == "complete" and row.updated_at <= now - timedelta(hours=3):
            row.status, row.report_id = "new", None
            row.next_attempt_at, row.updated_at = now, now
            row.problem = "主力Listing缺少访客明细，等待重新获取报表"
    db.commit()


async def retry_pending():
    """See the collaboration README for environment and data scope."""
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    now = datetime.now(CN_TZ)
    if not 9 <= now.hour < 19 or (now.hour == 9 and now.minute < 15):
        return {"skipped": "outside retry window"}
    import database
    from scheduler_admin.service import resolve_job_setting
    from .service import get_business_engine
    with database.SessionLocal() as db:
        if not all(resolve_job_setting(db, job).enabled for job in (SCAN_JOB, NOTIFY_JOB)):
            return {"skipped": "weekly scan or notification disabled"}
        names = {s["shop_name"] for s in configs(db)}
        deliveries = db.query(WeeklyListingDelivery).all()
        frozen = {(d.week_start, d.user_id) for d in deliveries}
        pending_deliveries = [d for d in deliveries if d.status in ("pending", "sending", "verify_pending")]
        rows = db.query(WeeklyListingShop).order_by(WeeklyListingShop.updated_at).all()
        outstanding = [r for r in rows if r.shop in names and r.status != "blocked"
                       and r.week_start <= previous_week(now)
                       and (r.week_start < previous_week(now) or now.weekday() >= 1)
                       and (r.week_start, (r.result or {}).get("route", {}).get("user_id")) not in frozen
                       and (not ready_to_send({**(r.result or {}), "problem": r.problem}) or r.result.get("alerts"))]
        candidates_by_age = [(r.updated_at, r.week_start) for r in outstanding + pending_deliveries]
        start = min(candidates_by_age)[1] if candidates_by_age else None
    if start is None:
        return {"skipped": "no pending weekly reports"}
    deadline = now + timedelta(minutes=4)
    def allowed():
        return datetime.now(CN_TZ) < deadline
    with task_lock(database.engine, 71241011) as acquired:
        if not acquired:
            return {"skipped": "another scanner"}
        targets = {r.shop for r in outstanding if r.week_start == start}
        if targets:
            with database.SessionLocal(expire_on_commit=False) as db, get_business_engine().connect() as conn:
                shops, _, auths = prepare(db, conn, start, only_shops=targets)
                refresh_missing_details(db, start, targets, utcnow())
            slots = asyncio.Semaphore(3)
            async def collect(shop):
                async with slots:
                    if allowed():
                        await asyncio.to_thread(collect_one, database.SessionLocal, shop, start, now, deferred=True)
            await asyncio.gather(*(collect(shop) for shop in shops))
            if allowed():
                async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
                    try:
                        await asyncio.wait_for(scan_batch(database.SessionLocal, auths, start, TrafficGateway(http), now),
                                               timeout=max(1, (deadline - datetime.now(CN_TZ)).total_seconds()))
                    except asyncio.TimeoutError:
                        pass
                with database.SessionLocal(expire_on_commit=False) as db, get_business_engine().connect() as conn:
                    finish_results(db, conn, start, auths, shops=list(targets))
    if not allowed():
        return {"summary": f"{start} 数据重试已保存，下轮继续；未发送", "waiting": len(targets), "failed": 0}
    return await notify_week(start, allowed)


def register_scheduled_jobs(*, startup=False, quiet=False):
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is None:
        return
    from .weekly_test_run import JOB_ID, dispatch
    for job_id, function in ((SCAN_JOB, scan), (NOTIFY_JOB, notify), (RETRY_JOB, retry_pending), (JOB_ID, dispatch)):
        register_managed_job(scheduler, get_job_definition(job_id), function, startup=startup, quiet=quiet)
