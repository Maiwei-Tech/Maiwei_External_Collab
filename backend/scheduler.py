"""Shared APScheduler singleton for portal background jobs."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger


CN_TZ = ZoneInfo("Asia/Shanghai")
PROCESS_ROLE_ENV = "PORTAL_PROCESS_ROLE"

_scheduler: Optional[AsyncIOScheduler] = None
_suppress_shutdown_cancelled_errors = False


class _SuppressShutdownCancelledJobError(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not _suppress_shutdown_cancelled_errors:
            return True
        if record.msg != "Error running job %s":
            return True
        exc_info = record.exc_info
        if not exc_info:
            return True
        exc_type = exc_info[0]
        try:
            is_cancelled = issubclass(exc_type, asyncio.CancelledError)
        except TypeError:
            is_cancelled = False
        return not is_cancelled


def _install_shutdown_cancelled_error_filter() -> None:
    logger = logging.getLogger("apscheduler.executors.default")
    for existing in logger.filters:
        if isinstance(existing, _SuppressShutdownCancelledJobError):
            return
    logger.addFilter(_SuppressShutdownCancelledJobError())


def _register_jobs(
    scheduler: AsyncIOScheduler,
    *,
    startup: bool = True,
    quiet: bool = False,
) -> None:
    """Register scheduler.py-owned jobs through DB-backed admin settings."""
    from product_ops.auto_ai_job import (
        run_product_ops_ai_scan_job,
        run_product_ops_artwork_request_scan_job,
    )
    from product_ops.ai_bed_upload import run_product_ops_ai_bed_upload_job
    from scheduler_admin.registry import (
        JOB_ID_ATTENDANCE_BI_DAILY_SYNC,
        JOB_ID_ATTENDANCE_BI_MORNING_SYNC,
        JOB_ID_DATA_FRESHNESS_DAILY,
        JOB_ID_DB_LONG_QUERY_WATCHDOG,
        JOB_ID_OPS_LEDGER_DAILY,
        JOB_ID_MWKJ2_ANNUAL_YOY_REFRESH,
        JOB_ID_MWKJ2_PH_DIAGNOSTIC_PRECOMPUTE,
        JOB_ID_MWKJ2_PH_LISTING_LEADTIME_SNAPSHOT,
        JOB_ID_PRODUCT_OPS_AI_BED_UPLOAD,
        JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN,
        JOB_ID_PRODUCT_OPS_AI_SCAN,
        JOB_ID_TODO_DAILY_DIGEST,
        JOB_ID_PUHUO_COHORT_DAILY,
        JOB_ID_PUHUO_WEEKLY_PROFIT_SNAPSHOT,
        JOB_ID_MWKJ2_DENSITY_SNAPSHOT,
        get_job_definition,
    )
    from scheduler_admin.service import register_managed_job
    from todo.daily_digest import run_daily_push_job
    from mwkj2_api.index_bi_router import run_annual_yoy_monthly_refresh_job
    from mwkj2_api.inventory_router import run_ph_listing_leadtime_snapshot_job
    from mwkj2_api.product_diagnostic_router import run_ph_diagnostic_precompute_job

    
    if os.environ.get(PROCESS_ROLE_ENV, "").strip().lower() == "scheduler":
        from mwkj2_api.density_snapshot import run_density_snapshot_job

        register_managed_job(
            scheduler, get_job_definition(JOB_ID_MWKJ2_DENSITY_SNAPSHOT),
            run_density_snapshot_job, startup=False, quiet=quiet,
        )
        from mwkj2_api.weekly_profit_verification import run_weekly_profit_snapshot_job

        register_managed_job(
            scheduler, get_job_definition(JOB_ID_PUHUO_WEEKLY_PROFIT_SNAPSHOT),
            run_weekly_profit_snapshot_job, startup=False, quiet=quiet,
        )
        from feishu.puhuo_cohort_job import run_daily_report

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_PUHUO_COHORT_DAILY),
            run_daily_report,
            startup=False,
            quiet=quiet,
        )
        from attendance_bi.sync import run_attendance_morning_sync, run_attendance_sync

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ATTENDANCE_BI_DAILY_SYNC),
            run_attendance_sync,
            startup=False,
            quiet=quiet,
        )
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ATTENDANCE_BI_MORNING_SYNC),
            run_attendance_morning_sync,
            startup=False,
            quiet=quiet,
        )
        
        from db_watchdog.job import run_db_watchdog_job

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_DB_LONG_QUERY_WATCHDOG),
            run_db_watchdog_job,
            startup=False,
            quiet=quiet,
        )

    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_TODO_DAILY_DIGEST),
        run_daily_push_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_PRODUCT_OPS_AI_SCAN),
        run_product_ops_ai_scan_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN),
        run_product_ops_artwork_request_scan_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_PRODUCT_OPS_AI_BED_UPLOAD),
        run_product_ops_ai_bed_upload_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_MWKJ2_ANNUAL_YOY_REFRESH),
        run_annual_yoy_monthly_refresh_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_MWKJ2_PH_LISTING_LEADTIME_SNAPSHOT),
        run_ph_listing_leadtime_snapshot_job,
        startup=startup,
        quiet=quiet,
    )
    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_MWKJ2_PH_DIAGNOSTIC_PRECOMPUTE),
        run_ph_diagnostic_precompute_job,
        startup=startup,
        quiet=quiet,
    )
    from data_freshness.job import run_data_freshness_check_job

    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_DATA_FRESHNESS_DAILY),
        run_data_freshness_check_job,
        startup=startup,
        quiet=quiet,
    )
    from ops_ledger.job import run_ops_ledger_collect_job

    register_managed_job(
        scheduler,
        get_job_definition(JOB_ID_OPS_LEDGER_DAILY),
        run_ops_ledger_collect_job,
        startup=startup,
        quiet=quiet,
    )


def should_register_scheduler_in_web_process() -> bool:
    """Production web workers skip scheduler jobs; default single-process dev keeps old behavior."""
    return os.environ.get(PROCESS_ROLE_ENV, "").strip().lower() != "web"


def register_application_jobs(*, startup: bool = True, quiet: bool = False) -> None:
    """Register jobs that live outside scheduler.py against the shared scheduler singleton."""
    from store_lifecycle.jobs import register_scheduled_job as register_store_lifecycle
    register_store_lifecycle()
    _register_ops_opening_weekly_job(quiet=quiet)
    try:
        from warehouse_storage_fees.jobs import register_scheduled_job as register_storage_fees
        register_storage_fees(startup=startup, quiet=quiet)
    except Exception as exc:
        print(f"storage fee job register failed (ignored): {type(exc).__name__}")
    try:
        from procurement_clearance.retention import register_scheduled_job as register_retention
        register_retention()
    except Exception as exc:
        logging.getLogger(__name__).warning("clearance live inventory register failed: %s", type(exc).__name__)
    try:
        from stock_check.exception_job import register_scheduled_job as register_stock_exceptions

        register_stock_exceptions(startup=startup, quiet=quiet)
    except Exception as exc:
        print(f"stock exception mirror register failed (ignored): {type(exc).__name__}")
    try:
        from badminton.jobs import register_scheduled_job as register_badminton_pairing
        register_badminton_pairing(startup=startup, quiet=quiet)
    except Exception as exc:
        print(f"badminton pairing register failed (ignored): {exc}")
    if os.environ.get(PROCESS_ROLE_ENV) == "scheduler" and os.environ.get("LISTING_ARTWORK_RETRY_DISABLED") != "1":
        try:
            from listing.services.artwork_upload_retry import register_scheduled_job as register_artwork_upload_retry
            register_artwork_upload_retry(startup=startup, quiet=quiet)
        except Exception as exc:
            print(f"listing artwork upload retry register failed (ignored): {exc}")
        try:
            from listing.services.artwork_image_mirror import register_scheduled_job as register_artwork_image_mirror
            register_artwork_image_mirror(startup=startup, quiet=quiet)
        except Exception as exc:
            print(f"listing artwork image mirror register failed (ignored): {exc}")
    from supply_chain.archive import register_daily_directory_job, register_scheduled_job as register_sourcing_archive
    register_daily_directory_job(startup=startup, quiet=quiet)
    register_sourcing_archive(startup=startup, quiet=quiet)
    from supply_chain.registration import register_scheduled_job as register_sourcing_registration
    register_sourcing_registration(startup=startup, quiet=quiet)
    try:
        from listing.services.bulk_build.worker import register_scheduled_job as register_bulk_queue

        register_bulk_queue(startup=startup, quiet=quiet)
    except Exception as exc:
        print(f"listing bulk queue register failed (ignored): {exc}")
    
    
    

    try:
        from listing.services.artwork_autoqueue import register_scheduled_job as register_autoqueue

        register_autoqueue(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing artwork autoqueue register failed (ignored): {e}")

    try:
        from listing.services.artwork_deadline import register_scheduled_job as register_artwork_deadline
        register_artwork_deadline(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing artwork deadline register failed (ignored): {e}")

    
    
    
    try:
        from listing.services.master_backfill import register_scheduled_job as register_master_backfill

        register_master_backfill(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing master backfill register failed (ignored): {e}")

    try:
        from product_lifecycle.jobs import register_scheduled_job as register_lifecycle

        register_lifecycle(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"product lifecycle rebuild register failed (ignored): {e}")

    try:
        from listing.services.ai_sourcing_weekly import register_scheduled_job as register_ai_sourcing_weekly

        register_ai_sourcing_weekly(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing AI sourcing weekly register failed (ignored): {e}")

    try:
        from listing.services.ai_daily_radar import register_scheduled_job as register_ai_daily_radar

        register_ai_daily_radar(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing AI daily radar register failed (ignored): {e}")

    try:
        from listing.services.sales_spike_radar import register_scheduled_job as register_spike_radar

        register_spike_radar(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing spike radar register failed (ignored): {e}")

    try:
        from listing.services.image_opt_radar import register_scheduled_job as register_image_opt_radar

        register_image_opt_radar(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing image-opt radar register failed (ignored): {e}")

    try:
        from listing.services.schema_refresh_job import register_scheduled_job as register_schema_refresh

        register_schema_refresh(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing schema refresh register failed (ignored): {e}")

    try:
        from listing.services.submission_recheck import register_scheduled_job as register_submission_recheck

        register_submission_recheck(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing submission recheck register failed (ignored): {e}")

    try:
        from listing.services.artwork_autofill import register_scheduled_job as register_artwork_autofill

        register_artwork_autofill(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing artwork autofill register failed (ignored): {e}")

    try:
        from listing.services.image_ip_scan import register_scheduled_job as register_image_ip_scan

        register_image_ip_scan(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing image ip scan register failed (ignored): {e}")

    try:
        from listing.services.golden_sampler import register_scheduled_job as register_golden_sampler

        register_golden_sampler(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing golden sampler register failed (ignored): {e}")

    try:
        from stores.sync_job import register_scheduled_job as register_store_acl_sync

        register_store_acl_sync(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"store ACL sync register failed (ignored): {e}")

    try:
        from listing.services.lingxing_master_sync import register_scheduled_job as register_lingxing_master_sync

        register_lingxing_master_sync(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"lingxing master sync register failed (ignored): {e}")

    try:
        from listing.services.orphan_reconcile import register_scheduled_job as register_orphan_reconcile

        register_orphan_reconcile(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"orphan reconcile register failed (ignored): {e}")

    try:
        from amz_inventory.restock_alert import register_scheduled_job as register_restock_alert

        register_restock_alert(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"restock alert push register failed (ignored): {e}")

    try:
        from erp_purchase_plans.scheduler_job import register_scheduled_jobs as register_erp_purchase_plans

        register_erp_purchase_plans(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"ERP purchase plans sync register failed (ignored): {e}")

    try:
        from erp_purchase_orders.scheduler_job import register_scheduled_jobs as register_erp_purchase_orders

        register_erp_purchase_orders(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"ERP purchase orders sync register failed (ignored): {e}")

    try:
        from erp_product_info.scheduler_job import register_scheduled_jobs as register_erp_product_info

        register_erp_product_info(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"ERP product info sync register failed (ignored): {e}")

    try:
        from purchase_plan_sheet.job import register_scheduled_job as register_purchase_plan_sheet

        register_purchase_plan_sheet(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"purchase plan sheet sync register failed (ignored): {e}")

    try:
        from clearance_bi.collector import register_scheduled_job as register_clearance_bi

        register_clearance_bi(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"clearance bi weekly snapshot register failed (ignored): {e}")

    try:
        from amz_daily_sheet.job import register_scheduled_job as register_amz_daily_sheet

        register_amz_daily_sheet(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"amz daily sheet register failed (ignored): {e}")

    try:
        from amz_daily_sheet.weekly_jobs import register_scheduled_jobs as register_listing_weekly

        register_listing_weekly(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"amz listing weekly register failed (ignored): {type(e).__name__}")

    try:
        from amz_daily_sheet.growth_jobs import register_scheduled_jobs as register_listing_growth
        register_listing_growth(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"amz listing growth register failed (ignored): {type(e).__name__}")

    try:
        from amz_business_orders.jobs import register_scheduled_jobs as register_business_orders
        register_business_orders(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"amz business orders register failed (ignored): {type(e).__name__}")

    try:
        from amz_returns.jobs import register_scheduled_jobs as register_amz_returns
        register_amz_returns(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"amz returns register failed (ignored): {type(e).__name__}")

    try:
        from purchase_negotiation.advice.jobs import register_scheduled_jobs as register_purchase_advice
        register_purchase_advice(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"purchase advice register failed (ignored): {type(e).__name__}")

    try:
        from purchase_supplier_refresh.service import register_scheduled_jobs as register_purchase_supplier_refresh
        register_purchase_supplier_refresh(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"purchase supplier refresh register failed (ignored): {type(e).__name__}")

    try:
        from purchase_warehouse.jobs import register_scheduled_job as register_pw_lingxing_retry

        register_pw_lingxing_retry(startup=startup, quiet=quiet)

        from purchase_warehouse.receiving.jobs import (
            register_scheduled_job as register_pw_pending_match,
        )

        register_pw_pending_match(startup=False, quiet=quiet)
    except Exception as e:
        print(f"purchase_warehouse lingxing retry register failed (ignored): {e}")

    try:
        from purchase_warehouse.jobs import register_inbound_retry_job

        register_inbound_retry_job(startup=False, quiet=quiet)
    except Exception as e:
        print(f"purchase_warehouse inbound retry register failed (ignored): {e}")

    try:
        from purchase_warehouse.urgency.progress_notify import register_scheduled_job as register_urgency_progress
        register_urgency_progress(startup=False, quiet=quiet)
    except Exception as e:
        print(f"purchase_warehouse urgency progress register failed (ignored): {e}")

    try:
        from weekly_forecast.jobs import register_scheduled_job as register_weekly_forecast_recalc

        register_weekly_forecast_recalc(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"weekly forecast recalc register failed (ignored): {e}")

    try:
        from restock_board.weekly_focus_jobs import register_scheduled_job as register_weekly_focus

        register_weekly_focus(startup=False, quiet=quiet)
    except Exception as e:
        print(f"weekly focus register failed (ignored): {e}")

    try:
        from restock_board.preanalysis import register_scheduled_job as register_preanalysis
        register_preanalysis(startup=False, quiet=quiet)
    except Exception as e:
        print(f"product preanalysis register failed (ignored): {e}")

    try:
        from restock_board.supply_jobs import register_scheduled_job as register_supply_tracking
        register_supply_tracking(startup=False, quiet=quiet)
    except Exception as e:
        print(f"puhuo supply tracking register failed (ignored): {e}")

    try:
        from restock_board.supply_reminders import register_scheduled_job as register_supply_reminders
        register_supply_reminders(startup=False, quiet=quiet)
    except Exception as e:
        print(f"puhuo supply reminders register failed (ignored): {e}")

    try:
        from restock_chain.jobs import register_scheduled_job as register_restock_chain
        register_restock_chain(startup=startup, quiet=quiet)
    except Exception as exc:  # noqa: BLE001
        print(f"restock chain job register failed (ignored): {exc}")

    try:
        from exam.ai_grading import register_scheduled_job as register_exam_ai_grading

        register_exam_ai_grading(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"exam AI grading register failed (ignored): {e}")

    try:
        from listing.services.copy_gen_job import register_scheduled_job as register_copy_gen

        register_copy_gen(startup=startup, quiet=quiet)
    except Exception as e:
        print(f"listing copy-gen register failed (ignored): {e}")


def _register_ops_opening_weekly_job(*, quiet: bool = False) -> None:
    if os.environ.get(PROCESS_ROLE_ENV) != "scheduler":
        return
    scheduler = get_scheduler()
    if scheduler is None:
        return
    try:
        from ops_opening.weekly_notify import run_weekly_shortfall_job
        from scheduler_admin.registry import JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL, get_job_definition
        from scheduler_admin.service import register_managed_job

        register_managed_job(scheduler, get_job_definition(JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL),
                             run_weekly_shortfall_job, startup=False, quiet=quiet)
    except Exception as exc:
        print(f"ops opening weekly shortfall register failed (ignored): {type(exc).__name__}")


def _snapshot_runtime_safe() -> None:
    """把本进程的 job 注册情况 + 心跳写进 DB,供 web worker 跨进程读取运行时状态。"""
    if _scheduler is None:
        return
    try:
        from scheduler_admin.service import snapshot_runtime_status

        snapshot_runtime_status(_scheduler)
    except Exception as e:
        print(f"[scheduler] runtime snapshot failed (ignored): {e}")


def reload_scheduler_settings() -> None:
    """Apply DB-backed scheduler settings inside the scheduler process."""
    if _scheduler is None:
        return
    _register_jobs(_scheduler, startup=False, quiet=True)
    register_application_jobs(startup=False, quiet=True)
    _snapshot_runtime_safe()


def _register_settings_reload_job(scheduler: AsyncIOScheduler) -> None:
    scheduler.add_job(
        reload_scheduler_settings,
        trigger=IntervalTrigger(seconds=60, timezone=CN_TZ),
        id="scheduler_settings_reload",
        name="Scheduler settings reload (60s)",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


def _register_ai_generation_queue_maintenance_job(
    scheduler: AsyncIOScheduler,
) -> None:
    from ai_generation_queue import run_ai_generation_queue_maintenance

    scheduler.add_job(
        run_ai_generation_queue_maintenance,
        trigger=IntervalTrigger(seconds=30, timezone=CN_TZ),
        id="ai_generation_queue_maintenance",
        name="AI generation queue maintenance (30s)",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


def init_scheduler() -> None:
    """Start the scheduler and register managed jobs once per process."""
    global _scheduler, _suppress_shutdown_cancelled_errors
    if _scheduler is not None and _scheduler.running:
        return
    _suppress_shutdown_cancelled_errors = False
    _install_shutdown_cancelled_error_filter()
    _scheduler = AsyncIOScheduler(timezone=CN_TZ)
    _register_jobs(_scheduler, startup=True)
    _register_settings_reload_job(_scheduler)
    _register_ai_generation_queue_maintenance_job(_scheduler)
    from monthly_targets.todo_bridge import maintain_confirmation_todos
    _scheduler.add_job(maintain_confirmation_todos, trigger=IntervalTrigger(seconds=60, timezone=CN_TZ),
                       id="monthly_target_confirmations", name="月度目标确认待办到期维护", replace_existing=True,
                       max_instances=1, coalesce=True)
    from fba_invoice.material_worker import tick as resume_invoice_materials
    _scheduler.add_job(resume_invoice_materials, trigger=IntervalTrigger(seconds=15, timezone=CN_TZ),
                       id="fba_invoice_materials", name="发票资料恢复队列", replace_existing=True,
                       max_instances=1, coalesce=True)
    from fba_invoice.material_feedback import tick as notify_invoice_materials
    _scheduler.add_job(notify_invoice_materials, trigger=IntervalTrigger(seconds=15, timezone=CN_TZ),
                       id="fba_invoice_material_feedback", name="发票资料进度及结果通知", replace_existing=True,
                       max_instances=1, coalesce=True)
    from fba_invoice.retention import register_scheduled_job as register_invoice_retention
    register_invoice_retention(_scheduler)
    from fba_invoice.material_sync.worker import register_scheduled_job as register_invoice_material_sync
    register_invoice_material_sync(_scheduler)
    _scheduler.start()
    for job in _scheduler.get_jobs():
        print(f"[scheduler] job={job.id} name={job.name} next_run={job.next_run_time}")


def shutdown_scheduler() -> None:
    """Stop the scheduler before the event loop closes."""
    global _scheduler, _suppress_shutdown_cancelled_errors
    if _scheduler is not None and _scheduler.running:
        _suppress_shutdown_cancelled_errors = True
        _scheduler.shutdown(wait=False)
        print("[scheduler] stopped")
    _scheduler = None


def get_scheduler() -> Optional[AsyncIOScheduler]:
    """Return the running scheduler singleton, or None before startup."""
    return _scheduler
