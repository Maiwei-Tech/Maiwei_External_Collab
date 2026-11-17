"""Opt-in daily calculation, production scheduler only; no DDL, notifications or ERP writes."""
import os
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from warehouse_storage_fees import availability


def refresh():
    if not availability.ENABLED or os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    import database
    from warehouse_storage_fees import service
    from warehouse_storage_fees.models import FeeSettings
    today = service.now().date()
    month = (today - timedelta(days=1)).replace(day=1)
    with database.SessionLocal() as db:
        settings = db.get(FeeSettings, 1)
        if not settings or not settings.auto_refresh or settings.effective_from >= today:
            return
        try:
            run, created = service.create_report(
                db, month, uuid5(NAMESPACE_URL, f"warehouse-storage-fees/{today}/{settings.version}"), 0)
        except HTTPException as exc:
            if exc.status_code in (409, 422):
                return
            raise
    if created:
        service.process_report(run["id"])


def register_scheduled_job(*, startup=True, quiet=False):
    if not availability.ENABLED or os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    scheduler = get_scheduler()
    if scheduler is not None:
        scheduler.add_job(refresh, "cron", hour=7, minute=10, timezone="Asia/Shanghai",
                          id="warehouse_storage_fees_daily", name="超期留仓费用（日结）",
                          replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
