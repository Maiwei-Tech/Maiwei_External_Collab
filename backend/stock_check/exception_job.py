"""只在独立 Scheduler 同步异常表，不写飞书、不启动新的 worker。"""
from contextlib import contextmanager
import logging
import os

from sqlalchemy import text

from config import config
from stock_check.exception_sources import EXCEPTION_SOURCES
from stock_check.exception_sync import sync_sheet

logger = logging.getLogger(__name__)
SYNC_LOCK_KEY = 20261012138


class ExceptionSyncError(RuntimeError):
    """Scheduler 的日志/管理页只收到安全错误，不能泄漏源表或 SQL 参数。"""


@contextmanager
def sync_lock(engine):
    if engine.dialect.name != "postgresql":
        raise RuntimeError("异常表生产同步只支持 Portal PostgreSQL")
    with engine.connect() as conn:
        acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:key)"),
                                     {"key": SYNC_LOCK_KEY}).scalar())
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SYNC_LOCK_KEY})
                conn.commit()


def run_exception_sync_job():
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "not_scheduler"}
    cfg = config.get("stock_check") or {}
    settings = cfg.get("exception_sheet") or {}
    if not cfg.get("enabled") or not settings.get("enabled", True):
        return {"skipped": "disabled"}
    import database

    try:
        with sync_lock(database.engine) as acquired:
            if not acquired:
                return {"skipped": "another_sync"}
            results, failed = [], False
            for source in EXCEPTION_SOURCES:
                try:
                    result = sync_sheet(database.SessionLocal, credentials=config.get("feishu") or {},
                                        source=source)
                    results.append(result)
                    logger.info("event=stock_check.exception_sync.completed source_id=%s records=%s synced_at=%s",
                                source.source_id, result["records"], result["synced_at"])
                except Exception as error:
                    failed = True
                    logger.error("event=stock_check.exception_sync.failed source_id=%s error_type=%s",
                                 source.source_id, type(error).__name__)
    except Exception as error:
        logger.error("event=stock_check.exception_sync.failed error_type=%s", type(error).__name__)
        raise ExceptionSyncError("异常表同步失败，请检查读取权限或联系数字化部。") from None
    if failed:
        raise ExceptionSyncError("部分异常表同步失败，已保留旧数据，请检查读取权限。") from None
    return {"records": sum(result["records"] for result in results),
            "synced_at": min(result["synced_at"] for result in results), "sources": results}


def register_scheduled_job(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_STOCK_EXCEPTION_SYNC, get_job_definition
    from scheduler_admin.service import register_managed_job

    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_STOCK_EXCEPTION_SYNC),
                             run_exception_sync_job, startup=startup, quiet=quiet)
