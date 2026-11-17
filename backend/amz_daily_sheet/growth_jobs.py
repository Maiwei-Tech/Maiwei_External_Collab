"""See the collaboration README for environment and data scope."""
import asyncio
import os
import uuid
from datetime import datetime

import httpx

from .growth_cards import build_cards
from .growth_models import ListingGrowthDelivery, ListingGrowthShop
from .growth_ranks import enrich
from .growth_rules import in_window
from .growth_sources import collect, configured_shops
from .weekly_delivery import DeliveryError, ListingSender, deliver
from .weekly_jobs import task_lock
from .weekly_models import utcnow
from .weekly_rules import CN_TZ
from .weekly_sources import directory

SCAN_JOB = "amz_listing_growth_scan"
NOTIFY_JOB = "amz_listing_growth_notify"


def collect_one(factory, business, shop, run_date):
    with factory() as db, business.connect() as conn:
        
        config = configured_shops(db, shop)[0]
        now = datetime.now(CN_TZ)
        return collect(db, conn, config, run_date, now,
                       deadline=now.replace(hour=16, minute=55, second=0, microsecond=0))


async def scan():
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    now = datetime.now(CN_TZ)
    if not in_window(now, "scan"):
        return {"skipped": "outside Friday collection window"}
    import database
    from .service import get_business_engine

    run_date = now.date()
    with task_lock(database.engine, 71241015) as acquired:
        if not acquired:
            return {"skipped": "another growth scanner"}
        factory, business = database.SessionLocal, get_business_engine()
        with factory() as db:
            names = [row["shop_name"] for row in configured_shops(db)]
            for name in names:
                if db.query(ListingGrowthShop).filter_by(run_date=run_date, shop=name).first() is None:
                    db.add(ListingGrowthShop(run_date=run_date, shop=name))
            db.commit()
        for name in names:
            if not in_window(datetime.now(CN_TZ), "scan"):
                break
            with factory() as db:
                row = db.query(ListingGrowthShop).filter_by(run_date=run_date, shop=name).one()
                if row.status == "complete":
                    continue
            try:
                result, auth = await asyncio.to_thread(collect_one, factory, business, name, run_date)
                await enrich(result, auth, deadline=now.replace(hour=16, minute=55, second=0, microsecond=0))
                problem = result.get("problem")
            except Exception:
                result, problem = {"shop": name, "alerts": []}, "本店取数失败，请检查数据源与店铺配置"
            with factory() as db:
                row = db.query(ListingGrowthShop).filter_by(run_date=run_date, shop=name).one()
                row.result, row.problem = result, problem
                row.status = "failed" if problem else "complete"
                row.updated_at = utcnow()
                db.commit()
        with factory() as db:
            rows = db.query(ListingGrowthShop).filter(
                ListingGrowthShop.run_date == run_date, ListingGrowthShop.shop.in_(names)).all()
            total = sum(len((r.result or {}).get("alerts", [])) for r in rows)
            gaps = sum((r.result or {}).get("rank_missing_count", 0) for r in rows)
            failed = sum(r.status != "complete" for r in rows)
            return {"summary": f"周五翻倍扫描：{len(rows)}店，{total}个产品翻倍，{gaps}个排名未齐，{failed}店取数未完成",
                    "run_date": run_date.isoformat(), "failed": failed,
                    "results": [{"shop": r.shop, "status": r.status, "problem": r.problem,
                                 "result": r.result} for r in rows]}


def plan_deliveries(db, conn, run_date, portal_url):
    names = [row["shop_name"] for row in configured_shops(db)]
    live = directory(conn, names)
    rows = {row.shop: row for row in db.query(ListingGrowthShop).filter_by(run_date=run_date).all()}
    frozen_shops = {name for delivery in db.query(ListingGrowthDelivery).filter_by(run_date=run_date)
                    for name in delivery.shops}
    groups, problems = {}, []
    for name in names:
        if name in frozen_shops:
            continue
        route, row = live[name], rows.get(name)
        problem = route.get("problem") or route.get("market_problem") or route.get("traffic_problem")
        if problem or row is None or row.status != "complete":
            problems.append({"shop": name, "problem": problem or (row.problem if row else None) or "本店扫描未完成"})
            continue
        if not (row.result or {}).get("alerts"):
            continue
        
        previous = row.result.get("route") or {}
        if any(str(previous.get(key)) != str(route.get(key)) for key in ("sid", "marketplace_id")):
            problems.append({"shop": name, "problem": "扫描后店铺身份改变，停止推送"})
            continue
        result = {**row.result, "route": route}
        groups.setdefault(route["user_id"], {"person": route["person"], "results": []})["results"].append(result)
    for user_id, group in groups.items():
        if db.query(ListingGrowthDelivery).filter_by(run_date=run_date, user_id=user_id).first():
            continue
        try:
            cards = build_cards(group["person"], run_date, group["results"], portal_url)
        except ValueError as exc:
            
            db.add(ListingGrowthDelivery(run_date=run_date, user_id=user_id, person=group["person"], part=1,
                shops=[row["shop"] for row in group["results"]], card={}, status="rejected", problem=str(exc),
                request_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, f"portal:listing-growth:{run_date}:{user_id}:1"))))
            problems.append({"person": group["person"], "problem": str(exc)})
            continue
        for part, card in enumerate(cards, 1):
            db.add(ListingGrowthDelivery(run_date=run_date, user_id=user_id, person=group["person"], part=part,
                shops=[row["shop"] for row in group["results"]], card=card,
                request_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, f"portal:listing-growth:{run_date}:{user_id}:{part}"))))
    db.commit()
    return problems


async def notify():
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    now = datetime.now(CN_TZ)
    if not in_window(now, "notify"):
        return {"skipped": "outside Friday delivery window"}
    import database
    from config import config
    from .service import get_business_engine

    run_date = now.date()
    with task_lock(database.engine, 71241014) as acquired:
        if not acquired:
            return {"skipped": "another growth notifier"}
        factory, business = database.SessionLocal, get_business_engine()
        with factory() as db, business.connect() as conn:
            problems = plan_deliveries(db, conn, run_date, (config.get("app") or {}).get("portal_base_url", ""))
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            sender = ListingSender(http)  
            for attempt in range(3):
                if not in_window(datetime.now(CN_TZ), "notify"):
                    break
                with factory() as db:
                    pending = db.query(ListingGrowthDelivery).filter(
                        ListingGrowthDelivery.run_date == run_date,
                        ListingGrowthDelivery.status.in_(("pending", "sending", "verify_pending"))).count()
                if not pending:
                    break
                try:
                    await sender.identify()
                except DeliveryError as exc:
                    if exc.retry and attempt < 2:
                        await asyncio.sleep(30 * (attempt + 1))
                        continue
                    problems.append({"problem": str(exc)})
                    break
                with factory(expire_on_commit=False) as db:
                    rows = db.query(ListingGrowthDelivery).filter_by(run_date=run_date).order_by(
                        ListingGrowthDelivery.user_id, ListingGrowthDelivery.part).all()
                    for row in rows:
                        if not in_window(datetime.now(CN_TZ), "notify"):
                            break
                        if row.status in ("sent", "unknown", "rejected"):
                            continue
                        
                        if row.status in ("sending", "verify_pending"):
                            await deliver(db, row, sender)
                            continue
                        if row.card.get("schema") != "2.0":
                            row.status, row.problem = "rejected", "旧版分片卡片未发送，请查看增长结果；不继续发送多条消息"
                            db.commit()
                            continue
                        enabled = {shop["shop_name"] for shop in configured_shops(db)}
                        scanned = {item.shop: (item.result or {}).get("route", {}) for item in
                                   db.query(ListingGrowthShop).filter(
                                       ListingGrowthShop.run_date == run_date,
                                       ListingGrowthShop.shop.in_(row.shops)).all()}
                        with business.connect() as conn:
                            live = directory(conn, row.shops)
                        if not set(row.shops) <= enabled or any(
                            route.get("problem") or route.get("market_problem") or route.get("traffic_problem")
                            or route.get("user_id") != row.user_id or route.get("person") != row.person
                            or any(str(scanned.get(name, {}).get(key)) != str(route.get(key))
                                   for key in ("sid", "marketplace_id"))
                            for name, route in live.items()
                        ):
                            row.status, row.problem = "rejected", "店铺停用、身份或运营映射变化，本卡片停止发送"
                            db.commit()
                            continue
                        await deliver(db, row, sender)
                        row.updated_at = utcnow()
                        db.commit()
                if attempt < 2:
                    await asyncio.sleep(30 * (attempt + 1))
        with factory() as db:
            rows = db.query(ListingGrowthDelivery).filter_by(run_date=run_date).all()
            confirmed = sum(bool(row.message_id) and row.status in ("sent", "verify_pending") for row in rows)
            return {"summary": f"周五翻倍提醒：确认发送{confirmed}/{len(rows)}张卡片，问题{len(problems)}处",
                    "run_date": run_date.isoformat(),
                    "failed": len(problems) + sum(row.status not in ("sent", "verify_pending") for row in rows),
                    "problems": problems,
                    "results": [{"person": row.person, "shops": row.shops, "part": row.part,
                                 "status": row.status, "problem": row.problem, "message_id": row.message_id,
                                 "card": row.card} for row in rows]}


def register_scheduled_jobs(*, startup=False, quiet=False):
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition
    from scheduler_admin.service import register_managed_job

    scheduler = get_scheduler()
    if scheduler is not None:
        for job_id, function in ((SCAN_JOB, scan), (NOTIFY_JOB, notify)):
            register_managed_job(scheduler, get_job_definition(job_id), function, startup=startup, quiet=quiet)
