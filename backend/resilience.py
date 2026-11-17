"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import contextlib
import os
import threading
import time
from typing import Dict, Tuple


class BulkheadFull(Exception):
    """并发已达上限,快速拒绝(不排队)。"""
    def __init__(self, name: str, limit: int):
        self.name = name
        self.limit = limit
        super().__init__(f"bulkhead[{name}] full (limit={limit})")


class CircuitOpen(Exception):
    """断路器打开中,快速失败。retry_after 秒后可再试。"""
    def __init__(self, name: str, retry_after: float):
        self.name = name
        self.retry_after = max(0.0, float(retry_after))
        super().__init__(f"circuit[{name}] open (retry_after={self.retry_after:.1f}s)")


class Bulkhead:
    """非阻塞并发上限:满了立刻 try_acquire()=False,由调用方转 503/降级。"""
    def __init__(self, name: str, limit: int):
        self.name = name
        self.limit = max(1, int(limit))
        self._sem = threading.BoundedSemaphore(self.limit)
        self._active = 0
        self._lock = threading.Lock()

    def try_acquire(self) -> bool:
        if self._sem.acquire(blocking=False):
            with self._lock:
                self._active += 1
            return True
        return False

    def release(self) -> None:
        try:
            self._sem.release()
        except ValueError:
            return  
        with self._lock:
            self._active = max(0, self._active - 1)

    @property
    def active(self) -> int:
        with self._lock:
            return self._active


class CircuitBreaker:
    """连续 fail_threshold 次基础设施故障 → open reset_timeout 秒 → half-open 放一个探针。线程安全。"""
    def __init__(self, name: str, fail_threshold: int = 5, reset_timeout: float = 20.0):
        self.name = name
        self.fail_threshold = max(1, int(fail_threshold))
        self.reset_timeout = max(1.0, float(reset_timeout))
        self._lock = threading.Lock()
        self._fails = 0
        self._opened_at = 0.0
        self._state = "closed"          
        self._probe_inflight = False

    def allow(self, now: float) -> bool:
        """能否放行(可能把 open→half_open,放行一个探针)。调用方须在 bulkhead 已占位后调用,
        保证被放行的探针一定会真正执行并回报结果(否则 half_open 会卡死)。"""
        with self._lock:
            if self._state == "closed":
                return True
            if self._state == "open":
                if now - self._opened_at >= self.reset_timeout:
                    self._state = "half_open"
                    self._probe_inflight = True
                    return True
                return False
            
            if self._probe_inflight:
                return False
            self._probe_inflight = True
            return True

    def record_success(self) -> None:
        with self._lock:
            self._fails = 0
            self._state = "closed"
            self._probe_inflight = False

    def record_failure(self, now: float) -> None:
        with self._lock:
            self._probe_inflight = False
            if self._state == "half_open":
                self._state = "open"
                self._opened_at = now
                return
            self._fails += 1
            if self._fails >= self.fail_threshold:
                self._state = "open"
                self._opened_at = now

    def retry_after(self, now: float) -> float:
        with self._lock:
            if self._state == "open":
                return max(0.0, self.reset_timeout - (now - self._opened_at))
            return 0.0

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            return {"state": self._state, "fails": self._fails,
                    "fail_threshold": self.fail_threshold, "reset_timeout": self.reset_timeout}



_INFRA_ERRORS: Tuple[type, ...] | None = None


def _infra_error_types() -> Tuple[type, ...]:
    global _INFRA_ERRORS
    if _INFRA_ERRORS is None:
        errs = [TimeoutError, OSError]  
        try:
            from sqlalchemy.exc import SQLAlchemyError  
            errs.append(SQLAlchemyError)
        except Exception:
            pass
        _INFRA_ERRORS = tuple(errs)
    return _INFRA_ERRORS


_registry: Dict[str, Tuple[Bulkhead, CircuitBreaker]] = {}
_registry_lock = threading.Lock()


def _env_int(name: str, default: int) -> int:
    try:
        v = os.environ.get(name)
        return int(v) if v not in (None, "") else int(default)
    except Exception:
        return int(default)


def _env_float(name: str, default: float) -> float:
    try:
        v = os.environ.get(name)
        return float(v) if v not in (None, "") else float(default)
    except Exception:
        return float(default)


def _get(name: str, bulkhead_limit: int, cb_threshold: int, cb_reset: float) -> Tuple[Bulkhead, CircuitBreaker]:
    with _registry_lock:
        pair = _registry.get(name)
        if pair is None:
            up = name.upper().replace("-", "_")
            limit = _env_int(f"RESILIENCE_{up}_LIMIT", bulkhead_limit)
            thr = _env_int(f"RESILIENCE_{up}_CB_THRESHOLD", cb_threshold)
            reset = _env_float(f"RESILIENCE_{up}_CB_RESET", cb_reset)
            pair = (Bulkhead(name, limit), CircuitBreaker(name, thr, reset))
            _registry[name] = pair
        return pair


@contextlib.contextmanager
def guard(name: str, *, bulkhead_limit: int = 4, cb_threshold: int = 5, cb_reset: float = 20.0):
    """套在重型业务MySQL调用外:
        with guard("trademark_scan"):
            flags = scan(...)
    先占 bulkhead(满→BulkheadFull),再查断路器(open→CircuitOpen);二者都由调用方转 503/降级。
    仅「基础设施类异常」(DB/超时)计入断路器失败,业务异常不计。默认参数可被
    RESILIENCE_<NAME>_LIMIT / _CB_THRESHOLD / _CB_RESET 环境变量覆盖。"""
    bh, cb = _get(name, bulkhead_limit, cb_threshold, cb_reset)
    
    
    if not bh.try_acquire():
        raise BulkheadFull(name, bh.limit)
    now = time.monotonic()
    if not cb.allow(now):
        bh.release()
        raise CircuitOpen(name, cb.retry_after(now))
    failed = False
    try:
        yield
    except _infra_error_types():
        failed = True
        cb.record_failure(time.monotonic())
        raise
    except Exception:
        
        raise
    else:
        cb.record_success()
    finally:
        bh.release()
        _ = failed  


def snapshot() -> Dict[str, Dict[str, object]]:
    """当前所有 guard 的 bulkhead/断路器状态(给监控/诊断用,P1-5)。"""
    with _registry_lock:
        items = list(_registry.items())
    out: Dict[str, Dict[str, object]] = {}
    for name, (bh, cb) in items:
        snap = cb.snapshot()
        snap.update({"bulkhead_limit": bh.limit, "bulkhead_active": bh.active})
        out[name] = snap
    return out
