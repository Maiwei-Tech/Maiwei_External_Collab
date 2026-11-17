"""Scheduler-only entrypoints; no runtime schema creation and no web workers."""
import asyncio
import os
from contextlib import contextmanager
from pathlib import Path
import httpx
from sqlalchemy import text
from .models import ReturnsSetting
from .periods import ReturnsJobRequest
from .service import enqueue
from .settings import Settings
from .storage import Storage


def scheduler_role():
    return os.getenv("PORTAL_PROCESS_ROLE", "web") == "scheduler"


def monthly_enqueue():
    if not scheduler_role():
        return {"skipped": "web process"}
    from database import SessionLocal
    count = 0
    with SessionLocal(expire_on_commit=False) as db:
        settings = db.get(ReturnsSetting, 1)
        if not settings:
            return {"enqueued": 0}
        from .catalog import active_authorized_shops
        eligible = active_authorized_shops(db, settings.shops)
        skipped = len(set(settings.shops) - set(eligible))
        for shop in eligible:
            params = ReturnsJobRequest(shop=shop).resolve()
            if params["month"] >= settings.activation_month:
                enqueue(db, shop, params["month"], Settings.load().minimax_model)
                count += 1
    return {"enqueued_or_existing": count, "skipped_ineligible": skipped}


@contextmanager
def dispatch_lock(engine):
    
    
    with engine.connect() as conn:
        if engine.dialect.name != "postgresql":
            raise RuntimeError("月度退货生产调度只支持 Portal PostgreSQL")
        acquired = conn.scalar(text("SELECT pg_try_advisory_lock(71241009)"))
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(71241009)"))
                conn.commit()


def dispatch():
    if not scheduler_role():
        return {"skipped": "web process"}
    from database import SessionLocal, engine
    from .gateway import Gateway
    from .worker import run_one
    settings = Settings.load()
    directory = os.getenv("AMZ_RETURNS_DATA_DIR", "")
    if not directory or not Path(directory).is_absolute():
        raise RuntimeError("请配置共享持久化绝对路径 AMZ_RETURNS_DATA_DIR")
    with dispatch_lock(engine) as acquired:
        if not acquired:
            return {"skipped": "another dispatcher"}
        async def run():
            async with httpx.AsyncClient(timeout=30, follow_redirects=False) as http:
                with SessionLocal(expire_on_commit=False) as db:
                    return await run_one(db, Gateway(settings, http), Storage(settings.data_directory))
        return asyncio.run(run())


def register_scheduled_jobs(*, startup=False, quiet=False):
    if not scheduler_role():
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is None:
        return
    for job_id, function in (("amz_returns_monthly_enqueue", monthly_enqueue), ("amz_returns_dispatch", dispatch)):
        register_managed_job(scheduler, get_job_definition(job_id), function, startup=startup, quiet=quiet)
