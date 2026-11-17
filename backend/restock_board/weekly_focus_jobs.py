"""Weekly automatic selection. Strictly scheduler-only; no startup generation."""
import logging
import os

from fastapi import HTTPException
from sqlalchemy import text

log = logging.getLogger(__name__)


def send_owner_digest(db, user):
    from restock_board.weekly_focus_notifications import notify_owner
    if notify_owner(db, user) == 'unconfirmed':
        raise RuntimeError('Weekly digest delivery unconfirmed; inspect portal receipt before retry')


def owner_ids(db):
    from mwkj2_api.inventory_router import _get_engine
    from restock_board.weekly_focus_api import canonical_owners

    with _get_engine().connect() as conn:
        names = conn.execute(text("""SELECT DISTINCT Merchandising FROM amz_shop_list
            WHERE Store_status IS NULL OR Store_status <> '授权异常'
        """)).scalars().all()
    return sorted(set(canonical_owners(db, names).values()))


def run_weekly_focus_job():
    
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "scheduler_role_required"}
    from database import SessionLocal
    from auth.models import User
    from portal.menu_access import require_any_menu
    from restock_board.weekly_focus_api import generate_my_week

    with SessionLocal() as db:
        ids = owner_ids(db)
    result = dict(generated=0, reused=0, denied=0, deferred=0, failed=0, notification_failed=0)
    def deliver(db, user):
        try:
            send_owner_digest(db, user)
        except Exception as exc:
            result["notification_failed"] += 1
            log.error("event=weekly_focus.notification_failed owner=%s error_type=%s",
                      user.id, type(exc).__name__, exc_info=True)
    gate = require_any_menu("amz_restock_workbench", "amz")
    
    
    for uid in ids:
        try:
            with SessionLocal() as db:
                user = db.get(User, uid)
                if user is None or not user.is_active:
                    result["denied"] += 1
                    continue
                gate(current_user=user, db=db)
                try:
                    saved = generate_my_week(current_user=user, db=db)
                except HTTPException as exc:
                    if exc.status_code != 409:
                        raise
                    result["deferred"] += 1
                    
                    deliver(db, user)
                    continue
                result["reused" if saved["reused"] else "generated"] += 1
                deliver(db, user)
        except HTTPException as exc:
            outcome = "denied" if exc.status_code in {401, 403} else "deferred" if exc.status_code == 409 else "failed"
            result[outcome] += 1
            log.warning("event=weekly_focus.operator_skipped owner=%s status=%s", uid, exc.status_code)
        except Exception as exc:
            result["failed"] += 1
            log.error("event=weekly_focus.operator_failed owner=%s error_type=%s", uid, type(exc).__name__, exc_info=True)
    log.info("event=weekly_focus.finished counts=%s", result)
    if result["failed"] or result["notification_failed"]:
        raise RuntimeError(f"Weekly focus partial failure: {result}; completed batches remain committed")
    return result


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_OPS_WEEKLY_FOCUS, get_job_definition
    from scheduler_admin.service import register_managed_job

    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_OPS_WEEKLY_FOCUS),
                             run_weekly_focus_job, startup=False, quiet=quiet)
