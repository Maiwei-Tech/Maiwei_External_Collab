"""No startup DDL, queue consumption in web processes, or outbound notifications."""
from datetime import date, timedelta
import logging
import os
import time
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, inspect, func
from .expense_models import ExpenseRequest, now
from .expenses import recover, settings, utc
from .job_models import RefreshJob, ScheduleCursor
from .models import StoreProfile
from .monitor_membership import is_monitored, monitored_filter
from .sources import refresh_operating_data, SourceContract

log = logging.getLogger(__name__)
_source_engine = None
MAX_REFRESH_JOBS_PER_TICK = 200
MAX_NATIVE_AD_JOBS_PER_TICK = 10
NATIVE_AD_DOMAINS = {"sb_ads", "sd_ads"}
INITIAL_LOOKBACK = {"sales": 90, "sp_ads": 90, "inventory_history": 60, "listing_history": 90}
MAX_PROFILES_PER_TICK = 500

REFRESH_WINDOWS = {"summary": (15, 1), "events": (15, 90), "details": (60, 30),
                   "sales": (1440, 30), "sp_ads": (1440, 14),
                   "listing_catalog": (60, 1), "inventory_history": (60, 1), "listing_history": (60, 1),
                   "sb_ads": (1440, 14), "sd_ads": (1440, 14)}


def source_engine():
    global _source_engine
    if _source_engine is None:
        from db_url import build_board_db_url
        _source_engine = create_engine(build_board_db_url(charset=True), pool_pre_ping=True,
                                       pool_size=1, max_overflow=0, pool_timeout=5,
                                       connect_args={"connect_timeout": 5, "read_timeout": 15, "write_timeout": 15})
    return _source_engine


def contracts():
    
    
    result = {}
    for domain, value in settings().get("source_contracts", {}).items():
        if domain in {"sales", "sp_ads", "sb_ads", "sd_ads"} and isinstance(value, dict) and value.get("evidence"):
            result[domain] = SourceContract(version=str(value.get("version", "observed-v1")),
                                            timezone=value.get("timezone"),
                                            attribution_window_days=value.get("attribution_window_days"),
                                            evidence=value["evidence"])
    return result


def execute_refresh(db, job, *, connection=None):
    profile = db.get(StoreProfile, job.profile_id)
    if profile is None:
        raise ValueError("PROFILE_NOT_FOUND")
    if not is_monitored(db, profile.id):
        return {"status": "CANCELED", "reason": "店铺已移出监控"}
    
    
    previous_result = job.result or {}
    first = date.fromisoformat(previous_result["next_from"]) if previous_result.get("next_from") else job.first
    segment_days = 7 if job.source in {"inventory_history", "listing_history"} else 90
    last = min(job.last, first + timedelta(days=segment_days - 1))
    def read(conn):
        if job.source == "summary":
            from .sources import refresh_shop_snapshot
            return refresh_shop_snapshot(db, profile, conn)
        if job.source in {"details", "operating_expenses", "listing_catalog", "inventory_history", "listing_history"}:
            from .detail_sources import refresh_shop_details
            if job.source != "details":
                return refresh_shop_details(db, profile, conn, first, last, domains=[job.source])
            return refresh_shop_details(db, profile, conn, first, last)
        if job.source == "events":
            from .event_sync import sync_events, DOMAINS
            previous = previous_result.get("domains", {}) if previous_result.get("segment_from", first.isoformat()) == first.isoformat() else {}
            domains = tuple(key for key, value in previous.items() if value.get("status") == "PARTIAL" and value.get("remaining")) or DOMAINS
            historical = {"force_baseline": True} if (job.last - job.first).days >= 90 else {}
            result = sync_events(db, profile, conn, first, last, domains=domains, **historical)
            result["domains"] = {**previous, **result["domains"]}
            return result
        return refresh_operating_data(db, profile, conn, first, last,
                                      domains=(job.source,), contracts=contracts())
    if connection is not None:
        result = read(connection)
    else:
        with source_engine().connect() as conn:
            result = read(conn)
    if job.source == "summary":
        return result
    completed = list(previous_result.get("completed_segments", []))
    paging = job.source == "events" and any(v.get("status") == "PARTIAL" and v.get("remaining") for v in result.get("domains", {}).values())
    if not paging:
        completed.append({"from": str(first), "to": str(last), "status": refresh_status(result)})
    remaining = paging or last < job.last
    result.update(segment_from=str(first), next_from=str(first if paging else last + timedelta(days=1)) if remaining else None,
                  remaining=remaining, completed_segments=completed,
                  requested_from=str(job.first), requested_to=str(job.last),
                  initial_history_requested=bool(previous_result.get("initial_history_requested")))
    
    result["initial_history_attempted"] = (result["initial_history_requested"] and job.source in INITIAL_LOOKBACK and not remaining
        and (job.last - job.first).days >= INITIAL_LOOKBACK.get(job.source, 1) - 1
        and all(p["status"] not in {"ERROR", "CANCELED"} for p in completed))
    return result


def process_refreshes(session_factory):
    from .native_ad_jobs import execute_native_ad_refresh, RefreshClaimLost
    if not settings().get("source_sync_enabled"):
        return
    deadline = time.monotonic() + 45
    processed = []
    native_count = 0
    for _ in range(MAX_REFRESH_JOBS_PER_TICK):
        if time.monotonic() >= deadline:
            break
        with session_factory() as db:
            stale = now() - timedelta(minutes=10)
            db.query(RefreshJob).filter(RefreshJob.status == "RUNNING", RefreshJob.started_at < stale).update(
                {RefreshJob.status: "QUEUED"}, synchronize_session=False)
            queued = db.query(RefreshJob).filter(RefreshJob.status == "QUEUED", RefreshJob.id.notin_(processed))
            if native_count >= MAX_NATIVE_AD_JOBS_PER_TICK:
                queued = queued.filter(~RefreshJob.source.in_(NATIVE_AD_DOMAINS))
            job = queued.order_by(RefreshJob.created_at).with_for_update(skip_locked=True).first()
            if job is None:
                db.commit()
                return
            job.status, job.started_at = "RUNNING", now()
            job_id = job.id
            claim_started_at = utc(job.started_at)
            processed.append(job_id)
            db.commit()
            try:
                if job.source in NATIVE_AD_DOMAINS:
                    native_count += 1
                    result = execute_native_ad_refresh(db, job)
                else:
                    result = execute_refresh(db, job)
                job.result = result
                continuing = result.get("remaining") or (job.source == "events" and any(value.get("status") == "PARTIAL" and value.get("remaining") for value in result.get("domains", {}).values()))
                job.status = "QUEUED" if continuing else refresh_status(result)
                job.finished_at = None if continuing else now()
                db.commit()
            except RefreshClaimLost:
                db.rollback()
            except Exception as exc:
                db.rollback()
                row = db.query(RefreshJob).filter_by(id=job_id).populate_existing().with_for_update().one_or_none()
                if row is None or row.status != "RUNNING" or utc(row.started_at) != claim_started_at:
                    db.rollback()
                    continue
                row.status, row.finished_at = "ERROR", now()
                row.result = {**(row.result or {}), "error_code": "SOURCE_UNAVAILABLE",
                              "message": "来源读取失败，已保留最近已知结果和已完成日期区间"}
                db.commit()
                log.warning("store_lifecycle.refresh_failed job=%s type=%s", job_id, type(exc).__name__)


def refresh_status(result):
    if result.get("status") == "CANCELED":
        return "CANCELED"
    if any(part.get("status") in {"ERROR", "PARTIAL"} for part in result.get("completed_segments", [])):
        return "PARTIAL"
    if "domains" in result:
        states = [v.get("status") for v in result["domains"].values()]
    elif result.get("summary"):
        states = [v.get("quality") for v in result["summary"].values()]
    else:
        states = [result.get("status")]
    if states and all(state == "ERROR" for state in states):
        return "ERROR"
    return "PARTIAL" if any(state in {"ERROR", "PARTIAL", "MISSING", "NOT_CONFIGURED", "UNKNOWN"} for state in states) else "SUCCEEDED"


def _scan_page(db, task, eligible):
    cursor = db.query(ScheduleCursor).filter_by(task=task).with_for_update(skip_locked=True).one_or_none()
    if cursor is None:
        return None, []
    query = db.query(StoreProfile).filter(eligible, monitored_filter()).order_by(StoreProfile.id).with_for_update(skip_locked=True)
    if cursor.profile_id is not None:
        
        boundary = StoreProfile.id >= cursor.profile_id if cursor.next_source else StoreProfile.id > cursor.profile_id
        page = query.filter(boundary).limit(MAX_PROFILES_PER_TICK).all()
        if page:
            return cursor, page
    return cursor, query.limit(MAX_PROFILES_PER_TICK).all()


def enqueue_due_refreshes(session_factory):
    if not settings().get("source_sync_enabled"):
        return
    with session_factory() as db, db.begin():
        cursor, profiles = _scan_page(db, "refresh", StoreProfile.sid.isnot(None))
        if not profiles:
            return
        profile_ids = [p.id for p in profiles]
        tick = now()
        recent = {(pid, source): created for pid, source, created in db.query(
            RefreshJob.profile_id, RefreshJob.source, func.max(RefreshJob.created_at)).filter(
                RefreshJob.profile_id.in_(profile_ids), RefreshJob.created_at >= tick - timedelta(days=1)
            ).group_by(RefreshJob.profile_id, RefreshJob.source)}
        active = {(pid, source) for pid, source in db.query(RefreshJob.profile_id, RefreshJob.source).filter(
            RefreshJob.profile_id.in_(profile_ids), RefreshJob.status.in_(["QUEUED", "RUNNING"]))}
        initialized = set(db.query(RefreshJob.profile_id, RefreshJob.source).filter(
            RefreshJob.profile_id.in_(profile_ids), RefreshJob.source.in_(INITIAL_LOOKBACK),
            RefreshJob.status.in_(["SUCCEEDED", "PARTIAL"]),
            RefreshJob.result["initial_history_attempted"].as_boolean().is_(True)).distinct())
        sources = tuple(REFRESH_WINDOWS)
        count = 0
        for profile in profiles:
            today = tick.astimezone(ZoneInfo(profile.timezone or "Asia/Shanghai")).date()
            start = sources.index(cursor.next_source) if cursor.profile_id == profile.id and cursor.next_source in sources else 0
            for i in range(start, len(sources)):
                source = sources[i]
                minutes, lookback = REFRESH_WINDOWS[source]
                if source in INITIAL_LOOKBACK and (profile.id, source) not in initialized:
                    lookback = INITIAL_LOOKBACK[source]
                previous = recent.get((profile.id, source))
                if (profile.id, source) in active or (previous and tick - utc(previous) < timedelta(minutes=minutes)):
                    continue
                last = today if source in {"events", "inventory_history", "listing_history"} else today - timedelta(days=1)
                db.add(RefreshJob(profile_id=profile.id, source=source, requested_by=profile.applicant_user_id,
                                  first=last - timedelta(days=lookback - 1), last=last,
                                  result={"initial_history_requested": True} if source in INITIAL_LOOKBACK
                                      and (profile.id, source) not in initialized else {}))
                count += 1
                if count >= MAX_REFRESH_JOBS_PER_TICK:
                    cursor.profile_id = profile.id
                    cursor.next_source = sources[i + 1] if i + 1 < len(sources) else None
                    return
            cursor.profile_id, cursor.next_source = profile.id, None


def poll_approvals(session_factory):
    if not settings().get("approval_poll_enabled"):
        return
    with session_factory() as db:
        ids = [r.id for r in db.query(ExpenseRequest.id).filter(
            ExpenseRequest.submit_status.in_(["SUBMITTING", "UNKNOWN", "SUBMITTED"]),
            (ExpenseRequest.approval_status.in_(["PENDING", "UNKNOWN"])) |
            (ExpenseRequest.terminal_at >= now() - timedelta(days=7)),
        ).order_by(ExpenseRequest.last_polled_at.asc().nullsfirst(), ExpenseRequest.created_at).limit(20).all()]
    for row_id in ids:
        with session_factory() as db:
            row = db.query(ExpenseRequest).filter_by(id=row_id).with_for_update(skip_locked=True).first()
            if row is None:
                continue
            try:
                recover(db, row)
            except Exception as exc:
                db.rollback()
                row = db.get(ExpenseRequest, row_id)
                row.last_polled_at = now()
                db.commit()
                log.warning("store_lifecycle.approval_read_failed id=%s type=%s", row_id, type(exc).__name__)
    from .approval_sync import poll_linked_approvals
    poll_linked_approvals(session_factory)
    from .expense_history_poll import poll_expense_history
    poll_expense_history(session_factory)
    from .approval_archive_jobs import poll_approval_archives
    poll_approval_archives(session_factory)


def reconcile_nurture(session_factory):
    from .service import materialize_nurture_days
    if not settings().get("nurture_rules", {}).get("enabled"):
        return
    with session_factory() as db, db.begin():
        cursor, profiles = _scan_page(db, "nurture", StoreProfile.stage == "NURTURING")
        for profile in profiles:
            materialize_nurture_days(db, profile)
            cursor.profile_id = profile.id


def complete_shop_identities(session_factory):
    if settings().get("source_sync_enabled"):
        from .identity_reconciliation import reconcile_existing
        with session_factory() as db:
            reconcile_existing(db)
            db.commit()


def run_jobs():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from database import SessionLocal
    if SessionLocal is None:
        return
    with SessionLocal() as db:
        schema = inspect(db.connection())
        if not schema.has_table(RefreshJob.__tablename__) or not schema.has_table(ScheduleCursor.__tablename__):
            return
    for action in (complete_shop_identities, enqueue_due_refreshes, process_refreshes, poll_approvals, reconcile_nurture):
        try:
            action(SessionLocal)
        except Exception as exc:
            log.warning("store_lifecycle.job_failed task=%s type=%s", action.__name__, type(exc).__name__)


def register_scheduled_job():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    cfg = settings()
    if not (cfg.get("source_sync_enabled") or cfg.get("approval_poll_enabled") or cfg.get("nurture_rules", {}).get("enabled")):
        return
    from scheduler import get_scheduler

    scheduler = get_scheduler()
    job_id = "store_lifecycle_reconcile"
    
    
    if scheduler is None or scheduler.get_job(job_id) is not None:
        return
    scheduler.add_job(run_jobs, "interval", minutes=5, id=job_id, replace_existing=True,
                      coalesce=True, max_instances=1, misfire_grace_time=120)
    log.info("store_lifecycle.schedule_registered job_id=%s", job_id)
