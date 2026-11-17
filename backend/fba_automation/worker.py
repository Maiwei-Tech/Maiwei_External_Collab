"""独立 Linux worker；Web/Scheduler 不导入或启动，不在运行时执行 DDL。"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
import uuid

from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

from listing.db import get_db_engine
from log_viewer.setup import setup_logging

from . import jobs, notifications, settings
from .errors import LeaseLost
from .diagnostics import diagnostic
from .service import execute

log = logging.getLogger("fba_automation.worker")


def _wait_for_database(error, failures, stop, phase):
    """仅连接类故障等待重连；不重放手上的任务或外部写请求。"""
    args = getattr(getattr(error, "orig", None), "args", ())
    temporary = isinstance(error, PoolTimeout) or (isinstance(error, DBAPIError) and (
        error.connection_invalidated or (args and args[0] in {2002, 2003, 2006, 2013, 2055})
    ))
    if not temporary:
        return False
    delay = min(60, 3 * 2 ** min(failures, 5))
    log.error("FBA database unavailable phase=%s retry_in=%ss diagnostic=%s",
              phase, delay, diagnostic(error))
    stop.wait(delay)
    return True


class Heartbeat:
    def __init__(self, engine, job, owner):
        self.engine, self.job, self.owner = engine, job, owner
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="fba-lease-heartbeat", daemon=True)

    def _run(self):
        while not self.stop.wait(15):
            try:
                jobs.heartbeat(self.engine, self.job["id"], self.job["version"], self.owner)
            except Exception as error:
                log.error("FBA lease heartbeat unavailable job=%s diagnostic=%s",
                          self.job["id"], diagnostic(error))
                return

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=3)


class Notifier:
    """通知独立轮询，长货件任务不会延迟已登记的提交错误。"""
    def __init__(self, engine, owner):
        self.engine, self.owner = engine, owner
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="fba-error-outbox", daemon=True)

    def _run(self):
        while not self.stop.is_set():
            try:
                for _ in range(10):
                    if self.stop.is_set() or not notifications.flush_one(self.engine, self.owner):
                        break
            except Exception as error:
                log.error("FBA error outbox unavailable diagnostic=%s", diagnostic(error))
            self.stop.wait(3)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=20)


def run():
    
    if not settings.flag("FBA_AUTOMATION_WORKER_ENABLED"):
        log.info("FBA automation worker is disabled")
        return
    settings.assert_worker_enabled()
    notifications.config_ready()
    engine = get_db_engine()
    owner = str(uuid.uuid4())
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    failures = 0
    while not stop.is_set():
        try:
            jobs.require_schema(engine)
            break
        except Exception as error:
            if not _wait_for_database(error, failures, stop, "startup"):
                raise
            failures += 1
    if stop.is_set():
        return
    with Notifier(engine, owner):
        _consume(engine, owner, stop)
    log.info("FBA automation worker stopped after current job")


def _consume(engine, owner, stop):
    failures = 0
    while not stop.is_set():
        settings.assert_worker_enabled()
        try:
            jobs.reap(engine)
            if stop.is_set():
                break
            job = jobs.claim_next(engine, owner)
        except Exception as error:
            if not _wait_for_database(error, failures, stop, "queue"):
                raise
            failures += 1
            continue
        if failures:
            log.info("FBA database recovered; resuming durable queue")
            failures = 0
        if job is None:
            stop.wait(3)
            continue
        try:
            with Heartbeat(engine, job, owner):
                execute(engine, job, owner)
        except LeaseLost:
            log.warning("FBA worker lost lease job=%s", job["id"])
        except Exception as error:
            
            log.error("FBA worker cannot persist job outcome job=%s diagnostic=%s",
                      job["id"], diagnostic(error))
            if _wait_for_database(error, failures, stop, "job_outcome"):
                failures += 1
                
                continue
            try:
                notifications.infrastructure_failure("无法保存任务执行结果，请检查执行进程和业务库")
            except Exception:
                log.error("FBA infrastructure notification failed")
            raise RuntimeError("FBA automation persistence unavailable") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--on-failure", action="store_true")
    args = parser.parse_args()
    setup_logging()
    if args.on_failure:
        if settings.flag("FBA_AUTOMATION_WORKER_ENABLED"):
            notifications.infrastructure_failure("专用执行进程已停止或达到重启上限，请检查 systemd 状态")
        return
    try:
        run()
    except Exception as error:
        log.error("FBA worker stopped unexpectedly diagnostic=%s", diagnostic(error))
        raise RuntimeError("FBA automation worker stopped; see website diagnostic log") from None


if __name__ == "__main__":
    main()
