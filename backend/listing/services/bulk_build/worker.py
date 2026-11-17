"""Scheduler-only dispatcher. Each row has its own killable process and durable lease."""
import logging
import multiprocessing
import os
import threading
import time

from listing.db import get_db_engine
from . import queue, store

logger = logging.getLogger(__name__)
ROW_TIMEOUT_SECONDS = 20 * 60
HEARTBEAT_SECONDS = 20


def execute_quantum(engine, batch):
    from . import runner
    with store.run_owner(batch['id'], batch['run_token']):
        store.assert_run_owner(engine)
        rows = store.list_rows(engine, batch['id'])
        pending = [r for r in rows if r['status'] == 'pending']
        processed = 0
        if pending:
            remaining = int(batch.get('run_limit') or 0) - int(batch.get('run_processed') or 0)
            if not batch.get('run_limit') or remaining > 0:
                result = runner.run_batch(engine, batch['id'], submit=bool(batch['run_submit']),
                                          limit=1, managed=True, log=logger.info)
                processed = sum(int(result.get(key) or 0) for key in ('done','failed','needImage'))
        else:
            candidates = [r for r in rows if r['status'] in ('checking','accepted')
                          and int(r.get('recheck_attempts') or 0) < queue.MAX_RECHECKS]
            candidates.sort(key=lambda r: (int(r.get('recheck_attempts') or 0), r['excel_row']))
            if candidates:
                row = candidates[0]
                store.update_row(engine, row['id'], recheck_attempts=int(row.get('recheck_attempts') or 0)+1)
                runner.reconcile_submission(engine, row, log=logger.info)
        status = queue.finish_quantum(engine, batch, processed=processed)
    if batch.get('run_submit') and status in ('done','failed','previewed'):
        from . import notify
        notify.notify_batch_done(engine,batch['id'],log=logger.info)


def _watchdog(stop_event, parent):
    started = time.monotonic()
    while not stop_event.wait(1):
        if parent is not None and not parent.is_alive():
            os._exit(125)
        if time.monotonic() - started >= ROW_TIMEOUT_SECONDS:
            os._exit(124)


def _child(batch):
    if os.environ.get('PORTAL_PROCESS_ROLE') != 'scheduler':
        raise RuntimeError('Bulk worker may only run in the scheduler service')
    
    stop_event = threading.Event()
    watchdog = threading.Thread(target=_watchdog,
                                args=(stop_event, multiprocessing.parent_process()), daemon=True)
    watchdog.start()
    engine = None
    portal_engine = None
    try:
        
        
        
        import database
        from db_url import build_main_db_url
        database.init_db(build_main_db_url(charset=False))
        portal_engine = database.engine
        engine = get_db_engine()
        execute_quantum(engine, batch)
    finally:
        stop_event.set()
        try:
            if engine is not None:
                engine.dispose()
        finally:
            if portal_engine is not None:
                portal_engine.dispose()


def _stop(process):
    process.terminate()
    process.join(timeout=10)
    if process.is_alive():
        process.kill()
        process.join(timeout=10)


def supervise(engine, batch, process):
    started = time.monotonic()
    try:
        while process.is_alive():
            if time.monotonic() - started >= ROW_TIMEOUT_SECONDS:
                
                _stop(process)
                queue.fail_quantum(engine,batch,'单行执行超过 20 分钟，已停止执行进程')
                return
            process.join(timeout=HEARTBEAT_SECONDS)
            if process.is_alive():
                current = store.get_batch(engine,batch['id'])
                if current and current.get('run_token') != batch['run_token']:
                    
                    process.join(timeout=60)
                    if process.is_alive():
                        _stop(process)
                    return
                queue.heartbeat(engine,batch['id'],batch['run_token'])
        if process.exitcode:
            reason = {124:'单行执行超过 20 分钟，子进程已停止',
                      125:'调度器退出，子进程已停止'}.get(process.exitcode,
                              f'执行进程退出，exitcode={process.exitcode}')
            queue.fail_quantum(engine,batch,reason)
    except BaseException:
        if process.is_alive():
            _stop(process)
        
        raise
    finally:
        process.join(timeout=5)


def run_job():
    
    if os.environ.get('PORTAL_PROCESS_ROLE') != 'scheduler':
        return {'skipped': 'role'}
    engine = get_db_engine()
    batch = queue.claim(engine)
    if not batch:
        return {'claimed': 0}
    process = multiprocessing.get_context('spawn').Process(target=_child, args=(batch,), daemon=True)
    try:
        process.start()
        supervise(engine,batch,process)
    except Exception as exc:
        logger.exception('event=listing.bulk.worker.failed batch_id=%s',batch['id'])
        queue.fail_quantum(engine,batch,type(exc).__name__)
        raise
    return {'claimed': 1, 'batch_id': batch['id']}


def register_scheduled_job(*, startup=True, quiet=False):
    if os.environ.get('PORTAL_PROCESS_ROLE') != 'scheduler':
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_LISTING_BULK_QUEUE, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler,get_job_definition(JOB_ID_LISTING_BULK_QUEUE),run_job,
                             startup=startup,quiet=quiet)
