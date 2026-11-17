"""补货链路每日任务(scheduler 进程,北京时间 12:30;手动触发结果一致)。

只读业务库(物流台账、FBA 收货流水、采购单、sale_all、建议快照),只写门户 PG 的 restock_chain_*
和 restock_track_tasks 的 chain_* 三列。不发任何消息、不写领星 / 飞书。
"""
import logging
import os
from datetime import timedelta

from sqlalchemy import text, update

from restock_board.supply_evidence import load_shops, load_snapshot, offer_key
from restock_board.supply_tracking_models import RestockTrackTask
from restock_chain import calc, events as events_mod, purchase_cycle, service, transit
from restock_chain.models import (CalendarEvent, ChainResult, ProductEvent, PurchaseCycle, TransitParam,
                                  TransitStat)

log = logging.getLogger(__name__)
JOB_ID = "restock_chain_daily"


def latest_snapshot_date(conn, today):
    from mwkj2_api.inventory_router import RESTOCK_SUGGESTION_TABLE
    return conn.execute(text(f"SELECT MAX(snapshot_date) FROM {RESTOCK_SUGGESTION_TABLE} WHERE snapshot_date <= :d"),
                        {"d": today}).scalar()


def flatten(source):
    return dict(sid=source["sid"], store=source["store"], asin=source["asin"], seller_sku=source["seller_sku"],
                local_sku=source["local_sku"], product_name=source["product_name"],
                stockout_date=source["stockout_date"], buy_total=source["buy_total"],
                local_total=source["local_total"], fba_available=source["fba_available"],
                transit=source["transit"])


def save_transit(db, stats, today, now):
    keys = set(stats) | {(p.site, p.channel) for p in db.query(TransitParam)}
    db.query(TransitStat).filter_by(calc_date=today).delete()
    for site, channel in keys:
        s = stats.get((site, channel), dict(p50=None, p80=None, samples=0, window="param"))
        db.add(TransitStat(site=site, channel=channel, calc_date=today, computed_at=now, **s))


def save_cycles(db, suggestions, now):
    for sku, s in suggestions.items():
        row = db.get(PurchaseCycle, sku) or PurchaseCycle(sku=sku)
        row.suggested_days, row.suggested_level, row.suggested_samples = s["days"], s["level"], s["samples"]
        row.suggested_from, row.suggested_to, row.suggested_at = s["from_"], s["to"], now
        db.add(row)


def pending_judgements(db, offers, today):
    """→ [(offer, event)]:还没判定过的 offer × 本站点未结束的需求事件。去年数据不会变,判过就不再查。"""
    peaks = db.query(CalendarEvent).filter_by(kind="demand_peak").filter(CalendarEvent.end_date >= today).all()
    done = {(p.sid, p.asin, p.seller_sku, p.event_id) for p in db.query(ProductEvent)}
    out = []
    for o in offers.values():
        site = service.site_of_store(o["store"])
        for e in peaks:
            if e.site == site and (o["sid"], o["asin"], o["seller_sku"], e.id) not in done:
                out.append((o, e))
    return out


def save_judgements(db, pending, daily, now):
    for o, e in pending:
        weekly = None
        key = offer_key(o["sid"], o["asin"], o["seller_sku"])
        if e.ly_start and e.ly_end and key in daily:
            weekly = events_mod.weekly_buckets(daily[key], e.ly_start, e.ly_end)
        j = events_mod.judge(weekly, e.keywords or [], o["product_name"])
        db.add(ProductEvent(sid=o["sid"], asin=o["asin"], seller_sku=o["seller_sku"], event_id=e.id,
                            judged_at=now, **j))


def compute_results(db, offers, today, now, snapshot_date):
    n = 0
    for o in offers.values():
        kind = calc.choose_kind(o["buy_total"], o["local_total"])
        coverage = (o["buy_total"] or 0) + (o["local_total"] or 0) + (o["fba_available"] or 0) + (o["transit"] or 0)
        row = db.get(ChainResult, (o["sid"], o["asin"], o["seller_sku"])) or ChainResult(
            sid=o["sid"], asin=o["asin"], seller_sku=o["seller_sku"])
        row.store, row.site = o["store"], service.site_of_store(o["store"])
        row.local_sku, row.product_name = o["local_sku"], o["product_name"]
        row.inputs_json = dict(stockout=o["stockout_date"], kind=kind, buyTotal=o["buy_total"],
                               localTotal=o["local_total"], fbaAvailable=o["fba_available"],
                               transit=o["transit"], coverageQty=coverage)
        row.snapshot_date, row.computed_at, row.result_json = snapshot_date, now, {}
        view = service.chain_view(db, row, today)
        row.result_json = {k: view[k] for k in ("status", "action", "kind", "target", "recommended", "remedies",
                                                 "channels", "coverageShort", "coverageQty", "lyPeakUnits",
                                                 "purchaseDays")}
        row.deadline, row.channel, row.kind = service.task_columns(view)
        row.target_event_id = (view.get("target") or {}).get("eventId")
        db.add(row)
        n += 1
    return n


def write_task_columns(db, now):
    """只改 chain_* 三列,用 Core UPDATE:不动 version(避免和运营同时保存撞乐观锁),不碰 due_at。

    只认本次运行算出的结果(computed_at == now);已不在最新快照里的旧结果不能再挂到任务上。
    """
    fresh = db.query(ChainResult).filter(ChainResult.computed_at == now)
    results = {(r.sid, r.asin, r.seller_sku): r for r in fresh}
    for t in db.query(RestockTrackTask).filter(RestockTrackTask.closed_at.is_(None)):
        r = results.get((t.sid, t.asin, t.seller_sku))
        values = (r.deadline, r.channel, r.kind) if r else (None, None, None)
        db.execute(update(RestockTrackTask.__table__).where(RestockTrackTask.__table__.c.id == t.id).values(
            chain_deadline=values[0], chain_channel=values[1], chain_kind=values[2]))


def run(*, today=None, now=None):
    import database
    from restock_board.supply_jobs import _business_conn, _read_only, _read_write, now_cn
    now = now or now_cn()
    today = today or now.date()
    with database.SessionLocal() as db:
        conn = _business_conn()
        try:
            _read_only(conn)
            snap_day = latest_snapshot_date(conn, today)
            if snap_day is None:
                return {"skipped": "no_snapshot"}
            offers = {k: flatten(v) for k, v in load_snapshot(conn, snap_day, load_shops(conn)).items()}
            stats = transit.transit_stats(transit.load_rows(conn, today), today)
            skus = {o["local_sku"] for o in offers.values() if o["local_sku"]}
            cycles = purchase_cycle.suggest_cycles(purchase_cycle.load_rows(conn, today), skus)
            pending = pending_judgements(db, offers, today)
            daily = {}
            if pending:
                ly = [e for _, e in pending if e.ly_start and e.ly_end]
                if ly:
                    since = min(e.ly_start for e in ly) - timedelta(days=7 * events_mod.BASELINE_WEEKS)
                    daily = events_mod.load_daily(conn, [(o["sid"], o["asin"], o["seller_sku"]) for o, _ in pending],
                                                  since, max(e.ly_end for e in ly))
        finally:
            _read_write(conn)
            conn.close()
        save_transit(db, stats, today, now)
        save_cycles(db, cycles, now)
        save_judgements(db, pending, daily, now)
        db.flush()
        n = compute_results(db, offers, today, now, snap_day)
        write_task_columns(db, now)
        db.commit()
    summary = dict(snapshotDate=snap_day.isoformat(), offers=n, transitKeys=len(stats), cycles=len(cycles),
                   judged=len(pending))
    log.info("event=restock_chain.finished %s", summary)
    return summary


def run_scheduled_job():
    try:
        return run()
    except Exception:
        log.exception("event=restock_chain.failed")
        raise


def run_manual_job():
    return run()


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_RESTOCK_CHAIN_DAILY, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_RESTOCK_CHAIN_DAILY), run_scheduled_job,
                             startup=False, quiet=quiet)
