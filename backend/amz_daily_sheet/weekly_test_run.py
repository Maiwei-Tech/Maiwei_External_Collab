"""See the collaboration README for environment and data scope."""
import asyncio
import json
import os
import uuid
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import text

from scheduler_admin.models import SchedulerJobRunLog
from .weekly_cards import build_cards
from .weekly_delivery import DeliveryError, ListingSender
from .weekly_jobs import SCAN_JOB, configs, task_lock
from .weekly_models import WeeklyListingTraffic, utcnow
from .weekly_rules import CN_TZ, analyze, candidates, previous_week, week_closed
from .weekly_sources import directory, known_days, load_shop, traffic_auth
from .weekly_traffic import TrafficGateway, advance, comparable, missing_traffic

JOB_ID = "amz_listing_weekly_test_dispatch"
KIND = "listing_weekly_test"
LOCK = 71241013


def details(row):
    return json.loads(row.details_json)


def save(db, row, data, message, *, status="running"):
    row.details_json = json.dumps(data, ensure_ascii=False)
    row.message, row.status = message[:500], status
    if status != "running":
        row.finished_at = datetime.now()
        row.duration_ms = max(0, int((row.finished_at - row.started_at).total_seconds() * 1000))
    db.commit()


def get_run(db, run_id):
    row = db.get(SchedulerJobRunLog, run_id)
    if row is None or row.job_id != SCAN_JOB or details(row).get("kind") != KIND:
        raise LookupError("单店试跑记录不存在")
    return row


def public(row):
    data = details(row)
    return {"run_id": row.id, "status": row.status, "message": row.message,
            **{k: data.get(k) for k in ("shop", "week_start", "recipient", "stage",
                "triggered_by", "send_confirmed_by", "cards", "deliveries", "checked_count", "alert_count",
                "comparable_count", "traffic_gaps")}}


def recipient(conn, user_id):
    rows = conn.execute(text(
        "SELECT `姓名` AS name, `账号状态` AS status FROM user_ids WHERE `用户 ID`=:uid"
    ), {"uid": user_id}).mappings().all()
    if len(rows) != 1 or str(rows[0]["status"]).strip() != "正常" or not rows[0]["name"]:
        raise ValueError("测试收件人未唯一匹配正常飞书账号")
    return {"user_id": user_id, "name": str(rows[0]["name"]).strip()}


def enqueue(db, conn, shop, user_id, actor):
    start = previous_week(datetime.now(CN_TZ))
    selected = [s for s in configs(db) if s["shop_name"] == shop]
    if len(selected) != 1:
        raise ValueError("店铺必须在每日单量表启用清单内")
    target = recipient(conn, user_id)
    
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})
    for row in db.query(SchedulerJobRunLog).filter(
        SchedulerJobRunLog.job_id == SCAN_JOB,
        SchedulerJobRunLog.started_at >= datetime.combine(start, datetime.min.time()),
    ).all():
        data = details(row)
        if (data.get("kind"), data.get("shop"), data.get("week_start"),
                (data.get("recipient") or {}).get("user_id")) == (KIND, shop, str(start), user_id):
            db.commit()
            return row
    row = SchedulerJobRunLog(job_id=SCAN_JOB, started_at=datetime.now())
    db.add(row)
    data = {"kind": KIND, "shop": shop, "week_start": str(start), "recipient": target,
            "triggered_by": actor, "stage": "collect", "deadline": str(utcnow() + timedelta(minutes=30))}
    save(db, row, data, f"单店试跑排队：{shop}；测试收件人：{target['name']}；仅生成预览")
    return row


def request_send(db, run_id, actor):
    row = db.query(SchedulerJobRunLog).filter_by(id=run_id).with_for_update().one_or_none()
    if row is None:
        raise LookupError("单店试跑记录不存在")
    row = get_run(db, run_id)
    data = details(row)
    if data["stage"] in ("send", "done", "unknown"):
        db.commit()
        return row
    if data["stage"] != "ready" or not data.get("cards"):
        raise ValueError("尚无完整卡片预览，不能发送")
    if date.fromisoformat(data["week_start"]) != previous_week(datetime.now(CN_TZ)):
        raise ValueError("预览已跨周，请生成本周试跑")
    data.update(stage="send", send_confirmed_by=actor,
                deadline=str(utcnow() + timedelta(minutes=30)))
    row.finished_at, row.duration_ms = None, None
    save(db, row, data, f"单店试跑待发送：{data['shop']} → {data['recipient']['name']}")
    return row


def retry_collection(db, run_id, actor):
    db.query(SchedulerJobRunLog).filter_by(id=run_id).with_for_update().one_or_none()
    row = get_run(db, run_id)
    data = details(row)
    if data["stage"] != "failed" or data.get("deliveries"):
        raise ValueError("仅允许重试尚无发送尝试的失败取数；发送结果需先对账")
    if date.fromisoformat(data["week_start"]) != previous_week(datetime.now(CN_TZ)):
        raise ValueError("试跑已跨周，请新建本周试跑")
    for key in ("source", "cards", "checked_count", "alert_count", "comparable_count", "traffic_gaps"):
        data.pop(key, None)
    data.update(stage="collect", retried_by=actor, retry_authorization=True,
                deadline=str(utcnow() + timedelta(minutes=30)))
    row.finished_at, row.duration_ms = None, None
    save(db, row, data, f"单店试跑重新取数：{data['shop']}；仍需预览后确认发送")
    return row


def collect(db, business, data):
    shop, start = data["shop"], date.fromisoformat(data["week_start"])
    selected = [s for s in configs(db) if s["shop_name"] == shop]
    if len(selected) != 1:
        raise ValueError("店铺已停用或不存在")
    cfg = selected[0]
    with business.connect() as conn:
        names = [shop]
        if cfg["sales_scope"] == "pan_eu":
            prefix = shop.split("-", 1)[0]
            names = sorted(set(conn.execute(text(
                "SELECT Shop_Name FROM amz_shop_list WHERE Shop_Name LIKE :prefix AND Shop_Name <> :uk"
            ), {"prefix": prefix + "-%", "uk": prefix + "-UK"}).scalars()) | {shop})
        routes = directory(conn, names)
        auths = {}
        for name, route in routes.items():
            if (not route.get("market") or route.get("traffic_problem")
                    or not week_closed(datetime.now(CN_TZ), route["market"], start)):
                raise ValueError("站点或授权状态异常，或监测周尚未结束")
            auth = traffic_auth(conn, name, route["marketplace_id"])
            if not auth:
                raise ValueError("店铺Amazon授权缺失或不唯一")
            auths[name] = auth
    
    return cfg, routes[shop], names, auths


async def step(db, business, row, gateway, sender, portal_url):
    data = details(row)
    if data["stage"] == "send":
        await send_cards(db, business, row, data, sender)
        return
    if utcnow() > datetime.fromisoformat(data["deadline"]):
        data["stage"] = "failed"
        save(db, row, data, "试跑取数超过30分钟，未发送；请检查数据源", status="failed")
        return
    cfg, route, names, auths = collect(db, business, data)
    start = date.fromisoformat(data["week_start"])
    if "source" not in data:
        known = known_days(db, data["shop"], start)
        source = await asyncio.to_thread(load_shop, cfg, route, start, datetime.now(CN_TZ), known)
        data.update(source=source, stage="traffic")
        save(db, row, data, f"单店试跑取数中：{data['shop']}；等待两周访客报表")
    if data["source"]["missing_days"]:
        data["stage"] = "failed"
        save(db, row, data, "销量日期不完整，未生成或发送完整卡片", status="failed")
        return
    pairs = []
    for name in names:
        metrics = []
        for first in (start - timedelta(days=7), start):
            traffic = db.query(WeeklyListingTraffic).filter_by(shop=name, week_start=first).one_or_none()
            if traffic is None:
                traffic = WeeklyListingTraffic(shop=name, week_start=first,
                    seller_id=auths[name]["seller_id"], marketplace_id=auths[name]["marketplace_id"])
                db.add(traffic)
                db.commit()
            if (data.get("retry_authorization") and traffic.status == "blocked"
                    and not traffic.report_id and traffic.seller_id == auths[name]["seller_id"]
                    and traffic.marketplace_id == auths[name]["marketplace_id"]):
                await gateway.authorize(auths[name])
                
                traffic.status = "creating" if traffic.requested_at else "new"
                traffic.next_attempt_at = utcnow()
                db.commit()
            await advance(db, traffic, auths[name], gateway, utcnow())
            if traffic.status == "blocked":
                data["stage"] = "failed"
                save(db, row, data, f"{name}：{traffic.problem}；未发送", status="failed")
                return
            metrics.append(traffic.metrics if traffic.status == "complete" else None)
        pairs.append(tuple(metrics))
    if any(old is None or new is None for old, new in pairs):
        return
    source = data["source"]
    traffic = comparable(pairs, source["members"])
    checked = candidates(source["members"], source["daily"], start)
    gaps = missing_traffic(pairs, names, checked, start)
    if checked and len(gaps) == len(checked):
        data.update(stage="failed", checked_count=len(checked), comparable_count=0, traffic_gaps=gaps)
        save(db, row, data, "主力Listing均无可比访客明细，未发送纯缺数卡片", status="failed")
        return
    alerts = analyze(source["members"], source["daily"], start, traffic=traffic)
    from restock_board.market_keywords import load_keywords
    with business.connect() as conn:
        for item in alerts:
            try:
                evidence = load_keywords(conn, item["asin"], shop=data["shop"])
                item["sorftime"] = {k: evidence[k] for k in ("available", "market", "fetchedAt")}
                item["sorftime"]["keywords"] = evidence["keywords"][:2]
            except Exception:
                item["sorftime"] = {"available": False}
    result = {**source, "shop": data["shop"], "route": route, "alerts": alerts,
              "traffic_gaps": gaps, "checked_count": len(checked),
              "comparable_count": len(checked) - len(gaps)}
    cards = build_cards(data["recipient"]["name"], start, [result], portal_url)
    for card in cards:
        card["header"]["title"]["content"] = "【单店测试】" + card["header"]["title"]["content"]
    data.update(stage="ready" if cards else "done", cards=cards,
                checked_count=len(checked), alert_count=len(alerts),
                comparable_count=len(checked) - len(gaps), traffic_gaps=gaps)
    save(db, row, data, f"{data['shop']}：核查{len(checked)}条，两周可比{len(checked) - len(gaps)}条，"
         f"缺数{len(gaps)}条，异常{len(alerts)}条；"
         + ("卡片待确认发送" if cards else "无异常，未发送"), status="success")


async def send_cards(db, business, row, data, sender):
    deliveries = data.setdefault("deliveries", [])
    
    if any(d["status"] in ("sending", "unknown") for d in deliveries):
        data["stage"] = "unknown"
        save(db, row, data, "发送结果未知，停止补发；需核对飞书", status="failed")
        return
    if utcnow() > datetime.fromisoformat(data["deadline"]):
        data["stage"] = "failed"
        save(db, row, data, "发送或回读超过30分钟，请核对已有消息编号；未重复发送", status="failed")
        return
    if date.fromisoformat(data["week_start"]) != previous_week(datetime.now(CN_TZ)):
        raise ValueError("试跑已跨周，停止新发送")
    with business.connect() as conn:
        live = recipient(conn, data["recipient"]["user_id"])
    if live != data["recipient"]:
        raise ValueError("测试收件人信息变化")
    await sender.identify()
    for index, card in enumerate(data["cards"]):
        if len(deliveries) <= index:
            deliveries.append({"status": "pending", "attempts": 0,
                "uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"portal:listing-test:{row.id}:{index}"))})
        delivery = deliveries[index]
        if delivery["status"] == "sent":
            continue
        if delivery.get("message_id"):
            if not await sender.verify(delivery["message_id"]):
                save(db, row, data, "消息已发出，等待回读验证；不重复发送")
                return
            delivery["status"] = "sent"
            save(db, row, data, "飞书消息回读成功")
            continue
        if delivery["attempts"] >= 3:
            raise ValueError("飞书安全重试已用尽")
        delivery["status"] = "sending"
        delivery["attempts"] += 1
        save(db, row, data, f"单店试跑发送中：{data['shop']} → {live['name']}")
        try:
            delivery["message_id"] = await sender.send(live["user_id"], card, delivery["uuid"])
        except DeliveryError as exc:
            delivery["status"] = "unknown" if exc.unknown else "pending" if exc.retry else "rejected"
            if exc.retry:
                save(db, row, data, "飞书明确限流，等待安全重试")
                return
            data["stage"] = "unknown" if exc.unknown else "failed"
            save(db, row, data, str(exc), status="failed")
            return
        delivery["status"] = "verify_pending"
        save(db, row, data, "已取得飞书消息编号，等待回读")
        if not await sender.verify(delivery["message_id"]):
            return
        delivery["status"] = "sent"
        save(db, row, data, "飞书消息回读成功")
    data["stage"] = "done"
    ids = ",".join(d["message_id"] for d in deliveries)
    save(db, row, data, f"单店试跑完成：{data['shop']} → {live['name']}；雅典娜；回读成功；{ids}", status="success")


async def dispatch():
    if os.getenv("PORTAL_PROCESS_ROLE", "web") != "scheduler":
        return {"skipped": "web process"}
    import database
    from config import config
    from .service import get_business_engine
    
    with task_lock(database.engine, 71241011) as acquired:
        if not acquired:
            return {"skipped": "another scanner"}
        with database.SessionLocal(expire_on_commit=False) as db:
            rows = db.query(SchedulerJobRunLog).filter_by(job_id=SCAN_JOB, status="running").order_by(
                SchedulerJobRunLog.id).all()
            row = next((r for r in rows if details(r).get("kind") == KIND), None)
            if row is None:
                return {"skipped": "no test request"}
            async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
                try:
                    await step(db, get_business_engine(), row, TrafficGateway(http), ListingSender(http),
                               (config.get("app") or {}).get("portal_base_url", ""))
                except Exception:
                    db.rollback()
                    db.refresh(row)
                    data = details(row)
                    uncertain = any(d["status"] == "sending" for d in data.get("deliveries", []))
                    data["stage"] = "unknown" if uncertain else "failed"
                    save(db, row, data, "发送结果未知，禁止重发" if uncertain else
                         "试跑失败，请核对店铺、收件人及数据源；已有消息仅凭编号对账", status="failed")
            return {"summary": row.message, "run_id": row.id, "failed": int(row.status == "failed")}
