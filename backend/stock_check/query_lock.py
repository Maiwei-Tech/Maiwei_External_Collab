"""Linux 网站库存有限查询门禁；物流阶段单独串行，允许取数与物流重叠。"""
from contextlib import contextmanager
from contextvars import ContextVar
import math
import os
from pathlib import Path
import stat
import time

from stock_check.timing import measure, observe

_request_state = ContextVar("stock_query_lock_state", default=None)


class QueryBusy(RuntimeError):
    """前面的查询未在等待窗口内完成。"""


class QueryLockError(RuntimeError):
    """查询锁目录或文件不可用；错误信息不包含私有路径。"""


@contextmanager
def query_lock(data_dir, timeout=600, *, slots=2):
    """最多两次完整查询；每次领星请求仍由既有接口锁串行。"""
    if os.name != "posix":
        raise QueryLockError("网站库存查询锁仅支持 Linux")
    import fcntl

    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("库存查询锁等待时间须为非负有限数值")
    if slots not in (1, 2):
        raise ValueError("库存查询槽位须为 1 或 2")
    directory = Path(data_dir)
    if not directory.is_absolute():
        raise QueryLockError("网站库存查询锁目录须为绝对路径")
    directory_fd = descriptor = token = None
    state = None
    try:
        with measure("queue"):
            try:
                directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
                info = os.fstat(directory_fd)
                if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                    raise QueryLockError("网站库存查询锁目录须归运行用户所有且权限为 0700")
                descriptors = []
                try:
                    for name in ("query.lock", "query-2.lock")[:slots]:
                        descriptors.append(_open_lock(directory_fd, name))
                except BaseException:
                    for opened in descriptors:
                        os.close(opened)
                    raise
                deadline = time.monotonic() + timeout
                try:
                    while descriptor is None:
                        for candidate in descriptors:
                            try:
                                fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                descriptor = candidate
                                break
                            except BlockingIOError:
                                continue
                        if descriptor is not None:
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise QueryBusy("前面排队的查询太多，过几分钟再查") from None
                        time.sleep(min(0.05, remaining))
                finally:
                    for candidate in descriptors:
                        if candidate != descriptor:
                            os.close(candidate)
            except OSError:
                raise QueryLockError("网站库存查询锁目录或锁文件不可用") from None
        state = {"directory": directory, "directory_fd": directory_fd, "trace_fd": None,
                 "trace_users": 0, "trace_memo": {}}
        token = _request_state.set(state)
        yield
    finally:
        
        
        if token is not None:
            _request_state.reset(token)
        if state is not None and state["trace_fd"] is not None:
            os.close(state["trace_fd"])
            state["trace_fd"] = None
        if descriptor is not None:
            os.close(descriptor)
        if directory_fd is not None:
            os.close(directory_fd)


def _open_lock(directory_fd, name):
    descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
                         0o600, dir_fd=directory_fd)
    info = os.fstat(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        os.close(descriptor)
        raise QueryLockError("网站库存查询锁须为运行用户所有的 0600 普通文件")
    return descriptor


def batch_traces():
    """仅门禁内的网站查询启用批量缓存；独立调用沿用即时写入。"""
    return _request_state.get() is not None


def trace_request_memo():
    state = _request_state.get()
    return state["trace_memo"] if state is not None else None


@contextmanager
def trace_query_lock(data_dir, timeout=600):
    """在批量缓存提交前串行物流；同一请求多 Tracer 可重入。"""
    state = _request_state.get()
    if state is None:
        yield
        return
    if Path(data_dir) != state["directory"]:
        raise QueryLockError("物流缓存须位于当前网站查询目录")
    if state["trace_fd"] is None:
        import fcntl
        descriptor = None
        try:
            with observe("trace_lock", "wait"):
                descriptor = _open_lock(state["directory_fd"], "trace.lock")
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise QueryBusy("前面排队的物流查询太多，过几分钟再查") from None
                        time.sleep(min(0.05, remaining))
            state["trace_fd"] = descriptor
        except BaseException:
            if descriptor is not None:
                os.close(descriptor)
            raise
    state["trace_users"] += 1
    try:
        yield
    finally:
        state["trace_users"] -= 1
        if state["trace_users"] == 0 and state["trace_fd"] is not None:
            os.close(state["trace_fd"])
            state["trace_fd"] = None
