"""人工确认的文件日志：关联请求、进程和 Amazon 操作，不记录凭证或业务正文。"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import os
import time


log = logging.getLogger(__name__)
_current = ContextVar("fba_confirmation_trace", default=None)


def request_id():
    current = _current.get()
    return current[2] if current else None


@contextmanager
def context(run_id, attempt, request_id):
    token = _current.set((run_id, attempt, request_id, time.monotonic()))
    try:
        yield
    except BaseException as error:
        record("interrupted", error=error)
        raise
    finally:
        _current.reset(token)


def record(stage, *, error=None, **fields):
    current = _current.get()
    if current is None:
        return  
    run_id, attempt, request_id, started = current
    data = dict(event="fba.confirm." + stage, run_id=run_id, attempt=attempt,
                request_id=request_id, pid=os.getpid(),
                elapsed_ms=round((time.monotonic() - started) * 1000), **fields)
    try:
        if error is not None:
            from fba_automation.diagnostics import diagnostic
            data["diagnostic"] = diagnostic(error)
        log.log(logging.ERROR if error is not None else logging.INFO,
                "%s", json.dumps(data, ensure_ascii=False))
    except Exception:
        pass  
