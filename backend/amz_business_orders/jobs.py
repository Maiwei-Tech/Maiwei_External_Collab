"""Daily enqueue plus small resumable batches, exclusively in the scheduler."""
import asyncio
import os
import time
from datetime import timedelta
import httpx
from amz_returns.lwa import LwaAuthorizationError, LwaTemporaryError
from amz_returns.transport import SpApiRequestError
from erp_purchase_plans.db import get_engine
from .catalog import load_catalog, refresh_token
from .gateway import Credentials, Gateway, quota_delay, request_id, utcnow
from .store import (
    LOCK_NAME, complete_page, defer_quota, due_states, enqueue, fail_page, job_lock,
    next_page_at, prepare_page, transaction,
)

DAILY_JOB = "amz_business_orders_daily"
DISPATCH_JOB = "amz_business_orders_dispatch"


def scheduler_role():
    return os.getenv("PORTAL_PROCESS_ROLE", "web").strip().lower() == "scheduler"


def settings():
    from config import config
    values = config.get("amz_business_orders") or {}
    return dict(initial_lookback_days=int(values.get("initial_lookback_days", 30)),
                pages_per_dispatch=int(values.get("pages_per_dispatch", 10)))


def daily_enqueue():
    if not scheduler_role():
        return {"skipped": "仅独立 Scheduler 执行"}
    options = settings()
    if not 1 <= options["initial_lookback_days"] <= 365:
        raise ValueError("initial_lookback_days 必须在 1 到 365 之间")
    try:
        
        
        with job_lock(get_engine(), LOCK_NAME + ":enqueue") as conn:
            if conn is None:
                return {"skipped": "另一每日建单进程正在执行"}
            with transaction(conn, LOCK_NAME + ":enqueue"):
                shops, rejected = load_catalog(conn)
                total = enqueue(conn, shops, utcnow(), options["initial_lookback_days"])
            failed = sum(row["reason"] != "shop_inactive" for row in rejected)
            inactive = len(rejected) - failed
            return {"processed": total, "failed": failed, "excluded": rejected,
                    "summary": f"已安排 {total} 个店铺，{failed} 个授权/目录异常，{inactive} 个停用店铺已排除"}
    except Exception as error:
        raise RuntimeError(f"企业订单每日建单失败：{type(error).__name__}") from None


def failure_kind(error, state):
    if isinstance(error, TimeoutError):
        return "amazon_http_network", True, False
    if isinstance(error, LwaTemporaryError):
        return "lwa_unavailable", True, False
    if isinstance(error, LwaAuthorizationError):
        return "lwa_unauthorized", False, False
    if isinstance(error, SpApiRequestError):
        status = error.status_code
        if status == 400 and state["next_token"] and state["token_restarts"] == 0:
            return "pagination_restart", True, True
        return f"amazon_http_{status or 'network'}", status is None or status == 429 or status >= 500, False
    return "invalid_orders_response", False, False


async def run_batch(conn, gateway, *, now=utcnow, limit=10, budget_seconds=50,
                    clock=time.monotonic, sleep=asyncio.sleep):
    
    
    deadline = clock() + budget_seconds
    result = dict(processed=0, failed=0, orders_written=0, business_orders_seen=0,
                  excluded=[], shops=[])
    while result["processed"] + result["failed"] < limit and clock() < deadline:
        with transaction(conn):
            shops, rejected = load_catalog(conn)
            due = due_states(conn, shops, now(), limit - result["processed"] - result["failed"])
            ready_at = None if due else next_page_at(conn, shops)
        result["excluded"] = rejected
        if not due:
            if ready_at is None:
                break
            delay = max(0, (ready_at - now()).total_seconds())
            if delay >= deadline - clock():
                break
            
            await sleep(min(5, max(0.05, delay)))
            continue
        catalog = {shop.key: shop for shop in shops}
        for state in due:
            if clock() >= deadline:
                break
            shop = catalog[state["seller_id"], state["marketplace_id"]]
            with transaction(conn):
                state = prepare_page(conn, state, shop, now())
            if state is None:
                continue
            try:
                
                with transaction(conn):
                    refresh = refresh_token(conn, shop)
                
                
                async with asyncio.timeout(30):
                    response = await gateway.page(state, shop, refresh)
                observed_at = now()
                delay = quota_delay(response.headers, observed_at)
                with transaction(conn):
                    counts = complete_page(conn, state, shop, response.json(), observed_at,
                                           request_id(response.headers.get("x-amzn-requestid")))
                    defer_quota(conn, state, observed_at + timedelta(seconds=delay))
                result["processed"] += 1
                result["orders_written"] += counts["written"]
                result["business_orders_seen"] += counts["business_seen"]
                result["shops"].append({"shop": shop.name, **counts})
            except (TimeoutError, LwaAuthorizationError, SpApiRequestError, ValueError, KeyError, TypeError, AttributeError) as error:
                code, retryable, restart = failure_kind(error, state)
                observed_at = now()
                headers = gateway.last_headers
                delay = quota_delay(headers, observed_at)
                with transaction(conn):
                    fail_page(conn, state, observed_at, code, retryable=retryable, retry_after=delay,
                              restart_token=restart, request_id=request_id(headers.get("x-amzn-requestid")))
                    defer_quota(conn, state, observed_at + timedelta(seconds=delay))
                result["failed"] += 1
                result["shops"].append({"shop": shop.name, "error_code": code})
    result["summary"] = f"成功处理 {result['processed']} 页，写入 {result['orders_written']} 单，失败 {result['failed']} 页"
    return result


def dispatch():
    if not scheduler_role():
        return {"skipped": "仅独立 Scheduler 执行"}
    options = settings()
    if not 1 <= options["pages_per_dispatch"] <= 50:
        raise ValueError("pages_per_dispatch 必须在 1 到 50 之间")
    try:
        credentials = Credentials.load()
        with job_lock(get_engine()) as conn:
            if conn is None:
                return {"skipped": "另一同步进程正在执行"}
            async def run():
                async with httpx.AsyncClient(timeout=30, follow_redirects=False) as http:
                    return await run_batch(conn, Gateway(http, credentials), limit=options["pages_per_dispatch"])
            return asyncio.run(run())
    except Exception as error:
        raise RuntimeError(f"企业订单分批同步失败：{type(error).__name__}") from None


def register_scheduled_jobs(*, startup=False, quiet=False):
    if not scheduler_role():
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is None:
        return
    for job_id, function in ((DAILY_JOB, daily_enqueue), (DISPATCH_JOB, dispatch)):
        register_managed_job(scheduler, get_job_definition(job_id), function,
                             startup=startup, quiet=quiet)
