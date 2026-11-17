from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from config import config

from .db import get_engine
from .sync import (
    PurchasePlanSyncOptions,
    STATE_KEY_INCREMENTAL,
    build_incremental_window,
    build_recent_backfill_window,
    get_last_success_end_time,
    save_sync_state,
    sync_purchase_plans_window,
)


def _section(*keys: str) -> Dict[str, Any]:
    node: Any = config
    for key in keys:
        if not isinstance(node, dict):
            return {}
        node = node.get(key) or {}
    return node if isinstance(node, dict) else {}


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _options_from_config() -> PurchasePlanSyncOptions:
    cfg = _section("erp_purchase_plans", "incremental")
    return PurchasePlanSyncOptions(
        initial_lookback_days=_int(cfg.get("initial_lookback_days"), 30),
        overlap_seconds=_int(cfg.get("overlap_seconds"), 60),
        page_length=_int(cfg.get("page_length"), 500),
        page_sleep_seconds=_float(cfg.get("page_sleep_seconds"), 1.1),
        upsert_batch_size=_int(cfg.get("upsert_batch_size"), 1),
    )


def run_incremental_sync_job() -> Dict[str, Any]:
    engine = get_engine()
    options = _options_from_config()
    now = datetime.now()
    last_success = get_last_success_end_time(engine, STATE_KEY_INCREMENTAL)
    window = build_incremental_window(
        now=now,
        last_success_end_time=last_success,
        options=options,
    )
    result = sync_purchase_plans_window(engine, window, options=options)
    save_sync_state(
        engine,
        sync_key=STATE_KEY_INCREMENTAL,
        last_success_end_time=window.end,
        summary=result,
    )
    print(f"[erp-purchase-plans] incremental done: {result}")
    return result


def run_recent_backfill_job() -> Dict[str, Any]:
    engine = get_engine()
    options = _options_from_config()
    backfill_cfg = _section("erp_purchase_plans", "backfill")
    days = _int(backfill_cfg.get("lookback_days"), 30)
    now = datetime.now()

    
    
    results: Dict[str, Any] = {}
    for field in ("creator_time", "update_time"):
        window = build_recent_backfill_window(
            now=now, lookback_days=days, search_field_time=field
        )
        results[field] = sync_purchase_plans_window(engine, window, options=options)
        print(f"[erp-purchase-plans] recent backfill [{field}] done: {results[field]}")

    return {"ok": True, "lookback_days": days, "rounds": results}


def register_scheduled_jobs(*, startup: bool = False, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import (
            JOB_ID_ERP_PURCHASE_PLANS_BACKFILL,
            JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL,
            get_job_definition,
        )
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[erp-purchase-plans] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL),
            run_incremental_sync_job,
            startup=startup,
            quiet=quiet,
        )
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ERP_PURCHASE_PLANS_BACKFILL),
            run_recent_backfill_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[erp-purchase-plans] scheduler register failed (ignored): {exc}")
