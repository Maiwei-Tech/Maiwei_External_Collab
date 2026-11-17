"""ERP product recipes join the existing managed scheduler and admin run action."""
import logging
import os

from config import config
from erp_purchase_plans.db import get_engine
from .settings import ProductInfoSettingsError, build_client, load_options
from .sync import ProductInfoSyncError, sync_lock, sync_product_info


JOB_ID = "erp_product_info_sync"
logger = logging.getLogger(__name__)


def run_sync_job():
    if os.environ.get("PORTAL_PROCESS_ROLE", "web").strip().lower() not in {"scheduler", "web"}:
        return {"status": "skipped", "skipped": "invalid_process_role", "error_code": "invalid_process_role"}
    try:
        options = load_options(config)
        with sync_lock(get_engine()) as conn:
            if conn is None:
                return {"status": "skipped", "skipped": "another_sync", "error_code": "another_sync"}
            result = sync_product_info(conn, client_factory=lambda: build_client(config), options=options)
    except Exception as error:
        code = (error.code if isinstance(error, ProductInfoSyncError) else
                "invalid_settings" if isinstance(error, ProductInfoSettingsError) else "sync_failed")
        logger.error("event=erp_product_info.sync_failed code=%s", code)
        raise ProductInfoSyncError(code, error.counts if isinstance(error, ProductInfoSyncError) else None) from None
    logger.info("event=erp_product_info.sync_completed candidates=%s synced=%s batches=%s failed_batches=%s",
                result["candidates"], result["synced"], result["batches"], result["failed_batches"])
    return result


def register_scheduled_jobs(*, startup=False, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE", "web").strip().lower() != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_ERP_PRODUCT_INFO_SYNC, get_job_definition
    from scheduler_admin.service import register_managed_job

    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_ERP_PRODUCT_INFO_SYNC),
                             run_sync_job, startup=startup, quiet=quiet)
