from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from config import config

from .db import get_engine
from .egress_probe import log_egress
from .sync import (
    LINGXING_EXPECTED_EGRESS,
    PurchaseOrderSyncOptions,
    STATE_KEY_INCREMENTAL,
    build_incremental_window,
    build_recent_backfill_window,
    get_last_success_end_time,
    lingxing_proxies,
    save_sync_state,
    sync_purchase_orders_window,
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


def _options_from_config() -> PurchaseOrderSyncOptions:
    cfg = _section("erp_purchase_orders", "incremental")
    return PurchaseOrderSyncOptions(
        initial_lookback_days=_int(cfg.get("initial_lookback_days"), 30),
        overlap_seconds=_int(cfg.get("overlap_seconds"), 60),
        page_length=_int(cfg.get("page_length"), 500),
        page_sleep_seconds=_float(cfg.get("page_sleep_seconds"), 1.1),
        upsert_batch_size=_int(cfg.get("upsert_batch_size"), 1),
    )


def run_incremental_sync_job() -> Dict[str, Any]:
    
    
    
    proxies = lingxing_proxies()
    log_egress(
        "erp-purchase-orders",
        proxies,
        expected_ip=LINGXING_EXPECTED_EGRESS if proxies else None,
    )

    engine = get_engine()
    options = _options_from_config()
    now = datetime.now()
    last_success = get_last_success_end_time(engine, STATE_KEY_INCREMENTAL)
    window = build_incremental_window(
        now=now,
        last_success_end_time=last_success,
        options=options,
    )
    result = sync_purchase_orders_window(engine, window, options=options)
    save_sync_state(
        engine,
        sync_key=STATE_KEY_INCREMENTAL,
        last_success_end_time=window.end,
        summary=result,
    )
    print(f"[erp-purchase-orders] incremental done: {result}")
    return result


def run_recent_backfill_job(lookback_days: Optional[int] = None) -> Dict[str, Any]:
    """按 create_time 回扫近 N 天。不传 lookback_days 走配置(默认 30)。

    首次补历史直接传大一点的天数手动跑一次,例如:
        python -c "import sys; sys.path.insert(0,'.'); \
from erp_purchase_orders.scheduler_job import run_recent_backfill_job as r; r(260)"
    不推进增量水位 —— 水位只由增量任务在整轮成功后推进。
    """
    engine = get_engine()
    options = _options_from_config()
    backfill_cfg = _section("erp_purchase_orders", "backfill")
    days = _int(
        lookback_days if lookback_days is not None else backfill_cfg.get("lookback_days"), 30
    )
    now = datetime.now()

    
    
    results: Dict[str, Any] = {}
    for field in ("create_time", "update_time"):
        window = build_recent_backfill_window(
            now=now, lookback_days=days, search_field_time=field
        )
        results[field] = sync_purchase_orders_window(engine, window, options=options)
        print(f"[erp-purchase-orders] recent backfill [{field}] done: {results[field]}")

    return {
        "ok": True,
        "lookback_days": days,
        "rounds": results,
        
        "orders_total": sum(int(r.get("orders") or 0) for r in results.values()),
    }


def register_scheduled_jobs(*, startup: bool = False, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import (
            JOB_ID_ERP_PURCHASE_ORDERS_BACKFILL,
            JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL,
            get_job_definition,
        )
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[erp-purchase-orders] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL),
            run_incremental_sync_job,
            startup=startup,
            quiet=quiet,
        )
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_ERP_PURCHASE_ORDERS_BACKFILL),
            run_recent_backfill_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[erp-purchase-orders] scheduler register failed (ignored): {exc}")
