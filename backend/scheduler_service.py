"""Dedicated APScheduler process for production multi-worker deployments."""
from __future__ import annotations

import asyncio
import os
import signal
from typing import Callable, Optional


def configure_runtime_environment() -> None:
    os.environ.setdefault("PORTAL_PROCESS_ROLE", "scheduler")
    no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if ".feishu.cn" not in no_proxy:
        no_proxy = f"{no_proxy},.feishu.cn" if no_proxy else ".feishu.cn"
        os.environ["NO_PROXY"] = no_proxy
        os.environ["no_proxy"] = no_proxy


def initialize_database_from_config() -> None:
    from config import config
    from database import init_db
    from db_url import build_main_db_url

    database_url = build_main_db_url(config["database"], charset=False)
    init_db(database_url)
    print("[scheduler-service] database initialized")


def initialize_scheduler_service(
    *,
    setup_logging_func: Optional[Callable[[], None]] = None,
    init_database: Callable[[], None] = initialize_database_from_config,
    init_scheduler_func: Optional[Callable[[], None]] = None,
    register_jobs_func: Optional[Callable[[], None]] = None,
) -> None:
    configure_runtime_environment()
    if setup_logging_func is None:
        from log_viewer.setup import setup_logging

        setup_logging_func = setup_logging
    setup_logging_func()
    init_database()

    from scheduler import init_scheduler, register_application_jobs

    (init_scheduler_func or init_scheduler)()
    (register_jobs_func or register_application_jobs)()

    
    
    try:
        from scheduler import get_scheduler
        from scheduler_admin.service import snapshot_runtime_status

        snapshot_runtime_status(get_scheduler())
    except Exception as exc:
        print(f"[scheduler-service] initial runtime snapshot failed (ignored): {exc}")

    
    
    
    
    
    
    
    
    
    try:
        from feishu import card_actions
        from purchase_warehouse.qc import card_handlers
        from listing.services import sets_review_handlers

        card_handlers.register()          
        from purchase_warehouse.exception_center import card_handlers as return_card_handlers

        return_card_handlers.register()   
        sets_review_handlers.register()   
        try:
            from yingdao import handlers as yingdao_handlers

            yingdao_handlers.register()   
        except Exception as exc:          # noqa: BLE001
            
            
            import logging

            logging.getLogger(__name__).exception("event=yingdao.register.failed err=%s", exc)
        try:
            from supply_chain import review_handlers

            review_handlers.register()   
        except Exception as exc:
            import logging

            logging.getLogger(__name__).error("event=supply_chain.card_register.failed error_type=%s", type(exc).__name__)
        try:
            from fba_invoice.material_notifications import register as register_invoice_materials
            register_invoice_materials()
        except Exception as exc:
            import logging
            logging.getLogger(__name__).error("event=fba_invoice.card_register.failed error_type=%s", type(exc).__name__)
        if card_actions.start():
            print("[scheduler-service] feishu card websocket started")
        else:
            print("[scheduler-service] feishu card websocket skipped "
                  "(role/switch gate closed)")
    except Exception as exc:              # noqa: BLE001
        print(f"[scheduler-service] feishu card websocket failed (ignored): {exc}")

    print("[scheduler-service] scheduler initialized")


async def run_scheduler_service() -> None:
    from amz_daily_sheet import runtime as daily_runtime

    daily_runtime.start_runtime()
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _request_stop(signum, _frame) -> None:
        print(f"[scheduler-service] received signal {signum}, stopping")
        daily_runtime.request_stop()
        loop.call_soon_threadsafe(stop_event.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _request_stop)
        except (AttributeError, ValueError):
            pass

    initialize_scheduler_service()
    print("[scheduler-service] running")
    try:
        await stop_event.wait()
    finally:
        from scheduler import shutdown_scheduler

        daily_runtime.request_stop()
        
        from scheduler import get_scheduler
        active_scheduler = get_scheduler()
        if active_scheduler is not None and active_scheduler.running:
            active_scheduler.pause()
        drained = await asyncio.to_thread(daily_runtime.wait_until_idle, 300)
        if not drained:
            print("[scheduler-service] daily sheet drain timed out; persisted batch will resume")
        shutdown_scheduler()
        print("[scheduler-service] stopped")


def main() -> None:
    try:
        asyncio.run(run_scheduler_service())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
