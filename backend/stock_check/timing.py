"""网站库存请求的分段耗时；只记录标识、阶段和耗时。"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import logging
import math
import time

logger = logging.getLogger(__name__)
_current = ContextVar("stock_query_timings", default=None)
_stack = ContextVar("stock_query_stage_stack", default=())
STAGES = ("queue", "inventory", "purchase", "logistics", "workbook")


@contextmanager
def request_timings(request_id):
    record = {"request_id": request_id, "seconds": dict.fromkeys(STAGES, 0.0), "operations": {}}
    token = _current.set(record)
    stack_token = _stack.set(())
    try:
        yield record
    finally:
        _stack.reset(stack_token)
        _current.reset(token)


@contextmanager
def measure(stage):
    record = _current.get()
    if record is None:
        yield
        return
    frame = {"started": time.monotonic(), "children": 0.0}
    parents = _stack.get()
    token = _stack.set((*parents, frame))
    logger.info("event=stock_query.stage.start request_id=%s stage=%s", record["request_id"], stage)
    try:
        yield
    finally:
        elapsed = time.monotonic() - frame["started"]
        record["seconds"][stage] += max(0.0, elapsed - frame["children"])
        if parents:
            parents[-1]["children"] += elapsed
        _stack.reset(token)
        logger.info("event=stock_query.stage.end request_id=%s stage=%s seconds=%.3f",
                    record["request_id"], stage, elapsed)


def timed(stage):
    def decorate(function):
        @wraps(function)
        def run(*args, **kwargs):
            with measure(stage):
                return function(*args, **kwargs)
        return run
    return decorate


@contextmanager
def observe(category, operation, **counts):
    """细分耗时；标签由代码固定提供，只接受数值计数，不记录业务参数。"""
    record = _current.get()
    if record is None:
        yield counts
        return
    started, failed = time.monotonic(), False
    logger.info("event=stock_query.operation.start request_id=%s category=%s operation=%s",
                record["request_id"], category, operation)
    try:
        yield counts
    except BaseException:
        failed = True
        raise
    finally:
        seconds = max(0.0, time.monotonic() - started)
        
        safe = {key: value for key, value in counts.items()
                if isinstance(value, (int, float)) and value >= 0
                and (isinstance(value, int) or math.isfinite(value))}
        entry = record["operations"].setdefault(category + "." + operation,
            {"calls": 0, "errors": 0, "seconds": 0.0, "counts": {}})
        entry["calls"] += 1
        entry["errors"] += int(failed)
        entry["seconds"] += seconds
        for key, value in safe.items():
            entry["counts"][key] = entry["counts"].get(key, 0) + value
        logger.info("event=stock_query.operation.end request_id=%s category=%s operation=%s seconds=%.3f error=%d counts=%s",
                    record["request_id"], category, operation, seconds, failed, safe)


def observed(category, operation):
    def decorate(function):
        @wraps(function)
        def run(*args, **kwargs):
            with observe(category, operation):
                return function(*args, **kwargs)
        return run
    return decorate


def operation_snapshot(record):
    """仅数值概要可随查询回包；单次操作日志关联同一 request_id。"""
    return {key: dict(value, seconds=round(value["seconds"], 3))
            for key, value in record["operations"].items()}
