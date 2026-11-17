"""备货执行跟踪：每日任务。只读业务库，只写本模块自己的表（restock_track_*），不发任何消息。

- 定时（调度进程）：每 15 分钟看一眼。当天建议快照到了、今天还没跑成功，就跑一遍；
  12:00 还没到，记一条「建议未生成」；之后到了就补跑。补跑之前当天不开、不关任务。
- 手动：定时任务管理页「手动触发」，立刻跑一遍（快照没到同样不开不关任务）。
- 演练：python -m restock_board.supply_jobs --dry-run —— 只读业务库和门户主库，
  在内存 SQLite 里算，不写任何表。
"""
import argparse
import json
import logging
import os
from collections import Counter
from datetime import date, datetime, time, timedelta

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from restock_board import supply_evidence as ev
from restock_board import supply_tracking as rules
from restock_board.supply_tracking_models import (
    RestockTrackDailyStat, RestockTrackEvent, RestockTrackLink, RestockTrackRun, RestockTrackTask,
)

log = logging.getLogger(__name__)
WINDOW_START = time(8, 45)
WINDOW_END = time(18, 0)
NO_DATA_AFTER = time(12, 0)
TABLES = (RestockTrackTask, RestockTrackLink, RestockTrackEvent, RestockTrackDailyStat, RestockTrackRun)
TRACKED = ("status", "category", "urgency", "purchase_stage", "ship_stage")


def now_cn():
    from mwkj2_api.inventory_router import CN_TZ
    return datetime.now(CN_TZ).replace(tzinfo=None)


def jsonable(value):
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def task_key(task):
    return (task.sid, task.asin, task.seller_sku.casefold())


def _fresh_fba(fba, sid, asin, seller_sku, generated_at):
    state = fba.get(ev.offer_key(sid, asin, seller_sku))
    return state if state and state.get("synced_at") and state["synced_at"] >= generated_at else None


def collect(conn, day):
    """读业务库：店铺、建议快照、预警。当天建议快照还没生成返回 None。"""
    generated = ev.snapshot_generated_at(conn, day)
    if generated is None:
        return None
    shops = ev.load_shops(conn)
    sources = ev.load_snapshot(conn, day, shops)
    operators = sorted({s["operator"] for s in shops.values()} - {"", "all", *ev.EXCLUDED_OPERATORS})
    alert_rows, alerts_missing = ev.load_alerts(conn, operators, day)
    head_pending = ev.merge_alerts(sources, alert_rows)
    return {"generated_at": generated, "sources": sources, "alerts_missing": alerts_missing,
            "head_pending": head_pending, "snapshot_rows": sum(1 for s in sources.values() if s["in_snapshot"])}


def _refresh(task, src):
    """用今天的来源刷新任务：最新数据、分类、急缓、断货标记。"""
    task.latest_json = jsonable(src)
    task.category = rules.classify(src)
    task.urgency = rules.urgency_of(src)
    task.alert_kinds = sorted(src.get("alert_kinds") or [])
    task.local_sku = src.get("local_sku") or task.local_sku
    task.product_name = (src.get("product_name") or task.product_name or "")[:255]
    task.owner_name = src.get("operator") or task.owner_name
    if src.get("in_snapshot") and src.get("fba_available") is not None and src["fba_available"] <= 0:
        task.stockout_seen = True
    task.stockout_date = ev._as_date(src.get("stockout_date")) or task.stockout_date


def _new_task(src, now, initial):
    reasons = rules.sources_of(src)
    task = RestockTrackTask(
        sid=src["sid"], store_name=src["store"][:100], asin=src["asin"], seller_sku=src["seller_sku"],
        opened_at=now, initial_stock=initial, open_reason=reasons[0], stockout_seen=False,
        system_json=jsonable(src), status="待运营确认", responsibility="进行中", version=1,
        created_at=now, updated_at=now)
    _refresh(task, src)
    return task


def _state(task):
    return {name: getattr(task, name) for name in TRACKED}


def _event(db, task, kind, before, after, now):
    db.add(RestockTrackEvent(task_id=task.id, event_type=kind, before_json=before, after_json=after,
                             actor="system", created_at=now))


def _sync_links(db, task, existing, purchase, ship, now):
    wanted = []
    for p in purchase["plans"]:
        wanted.append(("采购计划", p["plan_sn"], p["qty"], "本地 SKU 共享", p))
    for o in purchase["orders"]:
        wanted.append(("采购单", o["order_sn"], o["purchased"], "本地 SKU 共享", o))
    for a in ship["approvals"]:
        wanted.append(("发货审批", a["serial"], a["qty"], "精确", a))
    for ticket in ship.get("generator_tickets", []):
        wanted.append(("门户发货票" if ticket["id"] < 0 else "生成器发货票", str(ticket["id"]), ticket.get("taskQuantity"), "整票审批核对", ticket))
    for doc_type, doc_key, qty, method, detail in wanted:
        if not doc_key:
            continue
        link = existing.get((doc_type, doc_key))
        if link is None:
            link = RestockTrackLink(task_id=task.id, doc_type=doc_type, doc_key=doc_key[:64],
                                    match_method=method, created_at=now)
            db.add(link)
            existing[(doc_type, doc_key)] = link
        link.qty = qty
        link.detail = jsonable(detail)
        link.updated_at = now


def apply(db, conn, data, *, day, now, is_workday, owner_ids, sid=None, write_stats=True):
    """把一天的数据落到任务上：开 / 更新 / 关闭 / 重开，收证据，判状态，写统计。调用方负责 commit。"""
    sources = {k: src for k, src in data["sources"].items() if sid is None or src["sid"] == sid}
    task_query = db.query(RestockTrackTask)
    if sid is not None:
        task_query = task_query.filter(RestockTrackTask.sid == sid)
    open_tasks = {task_key(t): t for t in task_query.filter(RestockTrackTask.closed_at.is_(None)).with_for_update()}
    needed = {k: s for k, s in sources.items() if rules.sources_of(s)}
    fba = ev.load_fba(conn, {t.sid for t in open_tasks.values()} | {s["sid"] for s in needed.values()})
    
    needed = {k: s for k, s in needed.items()
              if rules.sources_of(s) != ["断货品"]
              or (_fresh_fba(fba, s["sid"], s["asin"], s["seller_sku"], data["generated_at"]) or {}).get("available", 0) <= 0}
    recent_closed = {}
    for t in (task_query
              .filter(RestockTrackTask.closed_at >= now - timedelta(days=rules.REOPEN_DAYS + 1))
              .order_by(RestockTrackTask.closed_at).with_for_update()):
        recent_closed[task_key(t)] = t
    known_sids = {sid for (sid,) in db.query(RestockTrackTask.sid).distinct()}
    counts = Counter()
    for key, src in needed.items():
        if key in open_tasks:
            continue
        closed = recent_closed.get(key)
        if closed is not None and rules.can_reopen(closed.closed_at, day):
            _event(db, closed, "重开", {"close_reason": closed.close_reason}, None, now)
            closed.closed_at, closed.close_reason, closed.not_needed_since = None, None, None
            if closed.decision in ("改量", "确认"):
                closed.decision_json = {**(closed.decision_json or {}), "reviewExpired": True}
            open_tasks[key] = closed
            counts["reopened"] += 1
        else:
            task = _new_task(src, now, initial=src["sid"] not in known_sids)
            db.add(task)
            db.flush()
            _event(db, task, "开", None, {"reason": task.open_reason, "category": task.category}, now)
            open_tasks[key] = task
            counts["opened"] += 1

    tasks = list(open_tasks.values())
    since_by_sku = {}
    for t in tasks:
        if t.local_sku:
            sku = t.local_sku.casefold()
            since_by_sku[sku] = min(since_by_sku.get(sku, t.opened_at.date()), t.opened_at.date())
    purchase_ev = ev.load_purchase(conn, since_by_sku)
    earliest = min((t.opened_at.date() for t in tasks), default=day)
    ship_ev = ev.load_shipping(conn, {t.local_sku for t in tasks if t.local_sku}, earliest, day)
    from . import supply_shipping_sync
    generator_ev = supply_shipping_sync.load(db, conn, tasks, sources)
    links = {}
    ids = [t.id for t in tasks]
    for i in range(0, len(ids), 500):
        for link in db.query(RestockTrackLink).filter(RestockTrackLink.task_id.in_(ids[i:i + 500])):
            links.setdefault(link.task_id, {})[(link.doc_type, link.doc_key)] = link

    from .supply_purchase import pending_receipts, receipt_status
    receipts = pending_receipts(db, links)
    closed_by = Counter()
    missing_alert_owners = {item["operator"] for item in data["alerts_missing"]}
    for t in tasks:
        key = task_key(t)
        src = sources.get(key)
        before = _state(t)
        if src is not None:
            old_source = t.latest_json or {}
            _refresh(t, src)
            decision_fields = ("buy", "local", "fba_available", "transit", "buying", "operator", "local_sku")
            if t.decision in ("改量", "确认") and not (t.decision_json or {}).get("reviewExpired") and any(
                    old_source.get(k) != src.get(k) for k in decision_fields):
                t.decision_json = {**(t.decision_json or {}), "reviewExpired": True}
                _event(db, t, "决定需复核", None, {"reason": "建议、库存或负责人已变化，原决定保留待复核"}, now)
        t.owner_user_id = owner_ids.get(t.owner_name)
        purchase = ev.purchase_for_task(purchase_ev, t.local_sku, t.opened_at)
        ship = ev.ship_for_task(ship_ev, t.store_name, t.local_sku, t.seller_sku, t.opened_at)
        ship = supply_shipping_sync.merge(ship, generator_ev.get(t.id, []))
        pending_purchase = receipt_status(purchase, links.get(t.id, {}), receipts)
        fba_state = _fresh_fba(fba, t.sid, t.asin, t.seller_sku, data["generated_at"])
        p_stage, p_due, p_late = rules.purchase_progress(purchase, day, is_workday)
        if pending_purchase == "待采购下单":
            submitted_at = min(receipts[l.doc_key].updated_at for l in links.get(t.id, {}).values()
                if l.doc_type == "purchase_action" and l.doc_key in receipts
                and receipts[l.doc_key].status == "success" and not (l.detail or {}).get("synced"))
            p_due = rules.deadline(submitted_at, rules.PURCHASE_ORDER_DAYS, is_workday)
        elif pending_purchase == rules.PURCHASE_SYNC_STAGE:
            p_due = None
        s_stage, s_due, s_late = rules.ship_progress(ship, is_workday,
                                                    fba_inbound=(fba_state["inbound"] if fba_state else
                                                                 (src or {}).get("transit", 0)))
        inbound_seen = bool((t.ship_json or {}).get("inbound_seen")) or (
            s_stage in ("物流在途", "已到仓") and fba_state is not None and fba_state["inbound"] > 0)
        t.purchase_stage, t.purchase_due_at = p_stage, p_due
        t.purchase_json = jsonable({**purchase, "late": p_late})
        t.ship_stage, t.ship_due_at = s_stage, s_due
        t.ship_json = jsonable({**ship, "late": s_late, "inbound_seen": inbound_seen})
        if t.due_at is None and t.category in rules.OPS_CATEGORIES:
            t.due_at = rules.operator_due(now, t.category, t.urgency, t.initial_stock, is_workday)
        _sync_links(db, t, links.setdefault(t.id, {}), purchase, ship, now)
        if t.owner_name in missing_alert_owners or pending_purchase:
            
            reason, since = None, None
        else:
            reason, since = rules.close_decision(
                stockout_seen=t.stockout_seen, not_needed_since=t.not_needed_since, src=src, fba=fba_state,
                executing=(rules.in_execution(p_stage, s_stage) or
                           (t.decision in ("改量", "确认") and not (t.decision_json or {}).get("reviewExpired"))),
                inbound_seen=inbound_seen, today=day,
                last_observed_date=t.updated_at.date() if t.updated_at else None)
        t.not_needed_since = since
        if reason:
            t.closed_at, t.close_reason, t.status, t.responsibility = now, reason, reason, "关闭"
            closed_by[reason] += 1
            _event(db, t, "关闭", before, {"reason": reason}, now)
        else:
            t.status, t.responsibility = rules.derive_status(
                category=t.category, owner_known=t.owner_user_id is not None, decision=t.decision,
                due_at=t.due_at, purchase_stage=p_stage, purchase_due=p_due, ship_stage=s_stage,
                ship_due=s_due, now=now)
            from restock_board.supply_decisions import refresh_decision
            refresh_decision(t, now, is_workday)
            if pending_purchase:
                t.status = pending_purchase
                t.purchase_stage = pending_purchase
                t.responsibility = ("系统" if pending_purchase in ("采购结果待核", rules.PURCHASE_SYNC_STAGE) else
                                    "采购" if p_due and now > p_due else "进行中")
            from .supply_state import projection
            current = projection(t, now, is_workday)
            t.status, t.responsibility = current["status"], current["responsibility"]
            after = _state(t)
            if after != before and before["status"] is not None and t.created_at != now:
                _event(db, t, "状态变化", before, after, now)
        t.updated_at = now

    return summarize(db, data, day, tasks, counts, closed_by, write_stats=write_stats)


def summarize(db, data, day, tasks, counts, closed_by, *, write_stats=True):
    """Full-day statistics are replaced only after every store has completed."""
    still_open = [t for t in tasks if t.closed_at is None]
    if write_stats:
        _write_daily_stats(db, day, still_open)
    db.flush()
    due_today = [t for t in still_open if t.due_at and t.due_at.date() == day
                 and t.status in ("待运营确认", "系统判断不补")]
    unmapped = sorted({t.owner_name or "" for t in still_open if t.owner_user_id is None})
    return {
        "snapshotDate": day.isoformat(), "snapshotGeneratedAt": jsonable(data["generated_at"]),
        "snapshotRows": data["snapshot_rows"], "alertsMissing": data["alerts_missing"],
        "headPending": len(data["head_pending"]), "headPendingItems": data["head_pending"],
        "opened": counts["opened"], "reopened": counts["reopened"], "closed": dict(closed_by),
        "open": len(still_open),
        "byCategory": dict(Counter(t.category for t in still_open)),
        "byStatus": dict(Counter(t.status for t in still_open)),
        "byResponsibility": dict(Counter(t.responsibility for t in still_open)),
        "byUrgency": dict(Counter(t.urgency for t in still_open)),
        "dueToday": len(due_today),
        "overdue": sum(1 for t in still_open if t.responsibility in ("运营", "采购", "审批")),
        "unmappedOwners": unmapped,
        "dueTodayTopOwners": Counter(t.owner_name for t in due_today).most_common(5),
    }


def _write_daily_stats(db, day, still_open):
    db.query(RestockTrackDailyStat).filter(RestockTrackDailyStat.stat_date == day).delete()
    for (sid, owner, status, resp), n in Counter(
            (t.sid, t.owner_user_id, t.status, t.responsibility) for t in still_open).items():
        db.add(RestockTrackDailyStat(stat_date=day, sid=sid, owner_user_id=owner, status=status,
                                     responsibility=resp, count=n))


def _workday_fn(db, day):
    from company_calendar.rules import is_workday, load_overrides
    overrides = load_overrides(db, day - timedelta(days=10))
    return lambda d: is_workday(d, overrides)


def _owner_ids(db, sources, tasks=()):
    from restock_board.weekly_focus_api import canonical_owners
    names = {s.get("operator") for s in sources.values()} | {t.owner_name for t in tasks}
    return canonical_owners(db, {n for n in names if n})


def _business_conn():
    from mwkj2_api.inventory_router import _get_engine, connect_with_retry
    return connect_with_retry(_get_engine(), attempts=1)


def _read_only(conn):
    conn.execute(text("SET SESSION TRANSACTION READ ONLY"))


def _read_write(conn):
    
    conn.rollback()
    conn.execute(text("SET SESSION TRANSACTION READ WRITE"))
    conn.commit()


def _has_run(db, day, status):
    return db.query(RestockTrackRun).filter_by(run_date=day, status=status).first() is not None


def run(*, trigger, day=None, force=False, now=None):
    from .supply_run_lock import run_lock
    with run_lock() as check_lock:
        if check_lock is None:
            return {"skipped": "already_running"}
        return _run_locked(trigger=trigger, day=day, force=force, now=now, check_lock=check_lock)


def _run_locked(*, trigger, day=None, force=False, now=None, check_lock):
    """正式跑一遍（写本模块的表）。当天快照没到：不开不关任务，只在该记的时候记一条「建议未生成」。"""
    import database
    from restock_board.read_budget import snapshot_read_budget
    from restock_board.publication_version import consistent_snapshot_connection
    from restock_board.supply_checkpoint import apply_stores
    now = now or now_cn()
    day = day or now.date()
    with database.SessionLocal() as db:
        if not force and _has_run(db, day, "success"):
            return {"skipped": "already_done"}
        conn = _business_conn()
        run_id = None
        try:
            consistent_snapshot_connection(conn)
            try:
                
                
                
                with snapshot_read_budget(conn, seconds=180, statement_ms=30000) as check_budget:
                    _read_only(conn)
                    generated = ev.snapshot_generated_at(conn, day)
                    check_budget()
                    if generated is None:
                        if (trigger == "manual" or now.time() >= NO_DATA_AFTER) and not _has_run(db, day, "no_data"):
                            db.add(RestockTrackRun(run_date=day, trigger=trigger, status="no_data",
                                                   error="建议未生成：当天的建议快照还没出来", started_at=now, finished_at=now))
                            db.commit()
                        return {"status": "no_data"}
                    run_row = RestockTrackRun(run_date=day, trigger=trigger, status="running", started_at=now)
                    db.add(run_row)
                    db.commit()
                    run_id = run_row.id
                    data = collect(conn, day)
                    if data is None:
                        raise RuntimeError("建议快照在读取期间不可用")
                    summary = apply_stores(db, conn, data, run_id=run_id, day=day, now=now,
                                           force=force, check_budget=check_budget, check_lock=check_lock)
                    check_lock()
                run_row = db.get(RestockTrackRun, run_id)
                run_row.status, run_row.summary = "success", jsonable(summary)
                run_row.snapshot_date, run_row.snapshot_generated_at = day, generated
                run_row.finished_at = now_cn()
                db.commit()
                log.info("event=puhuo_supply_track.finished trigger=%s open=%s", trigger, summary["open"])
                return summary
            except Exception as exc:
                db.rollback()
                if run_id is not None:
                    run_row = db.get(RestockTrackRun, run_id)
                    run_row.status, run_row.error, run_row.finished_at = "failed", str(exc)[:500], now_cn()
                    db.commit()
                raise
        finally:
            try:
                _read_write(conn)
            except Exception:
                
                
                conn.invalidate()
                raise
            finally:
                conn.close()


def run_scheduled_job():
    """调度进程每 15 分钟调一次；只在 8:45–18:00 之间干活。"""
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "scheduler_role_required"}
    now = now_cn()
    if not WINDOW_START <= now.time() <= WINDOW_END:
        return {"skipped": "outside_window"}
    from .supply_dispatch import sync_receipts
    import database
    with database.SessionLocal() as db:
        sync_receipts(db)
    return run(trigger="scheduler", now=now)


def run_manual_job():
    """定时任务管理页「手动触发」：立刻跑一遍（当天已跑过也重跑，结果一致）。"""
    return run(trigger="manual", force=True)


def dry_run(day=None):
    """只读演练：门户主库有任务表就先把未关闭 + 近 8 天关闭的任务复制进内存库，然后在内存里算。"""
    import database
    now = now_cn()
    day = day or now.date()
    engine = create_engine("sqlite://")
    for model in TABLES:
        model.__table__.create(engine)
    with sessionmaker(bind=engine)() as mem, database.SessionLocal() as portal:
        from .supply_shipping_models import RestockTrackShipment
        from .supply_dispatch_models import RestockDispatch
        for model in (RestockTrackShipment, RestockDispatch):
            if inspect(portal.get_bind()).has_table(model.__tablename__):
                model.__table__.create(engine)
                for row in portal.query(model):
                    mem.add(model(**{c.name: getattr(row, c.name) for c in model.__table__.columns}))
        existing = []
        if inspect(portal.get_bind()).has_table(RestockTrackTask.__tablename__):
            existing = portal.query(RestockTrackTask).filter(
                (RestockTrackTask.closed_at.is_(None))
                | (RestockTrackTask.closed_at >= now - timedelta(days=rules.REOPEN_DAYS + 1))).all()
            for t in existing:
                mem.add(RestockTrackTask(**{c.name: getattr(t, c.name) for c in RestockTrackTask.__table__.columns}))
            mem.flush()
        conn = _business_conn()
        try:
            _read_only(conn)
            data = collect(conn, day)
            if data is None:
                return {"status": "no_data", "snapshotDate": day.isoformat()}
            summary = apply(mem, conn, data, day=day, now=now, is_workday=_workday_fn(portal, day),
                            owner_ids=_owner_ids(portal, data["sources"], existing))
            portal.rollback()
            return {"dryRun": True, "existingTasks": len(existing), **summary}
        finally:
            _read_write(conn)
            conn.close()


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_PUHUO_SUPPLY_TRACK, get_job_definition
    from scheduler_admin.service import register_managed_job

    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_PUHUO_SUPPLY_TRACK),
                             run_scheduled_job, startup=False, quiet=quiet)


def main():
    parser = argparse.ArgumentParser(description="备货执行跟踪：只读演练（不写任何表）")
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    import database
    from config import config
    from db_url import build_main_db_url

    database.init_db(build_main_db_url(config["database"], charset=False))
    print(json.dumps(dry_run(args.date), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
