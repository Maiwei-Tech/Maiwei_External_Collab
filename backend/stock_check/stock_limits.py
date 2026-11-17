"""同一 Linux 主机库存进程共用的领星请求限流。审批侧使用本文件的独立副本。"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import logging
import math
import os
from pathlib import Path
import time




INTERRUPTED_REQUEST_GUARD = 300.0
logger = logging.getLogger(__name__)


class LimitUnavailable(RuntimeError):
    pass


class LimitTimeout(LimitUnavailable):
    """未在本次等待预算内获得接口或完成共享冷却。"""


@dataclass
class RequestPermit:
    waited: float = 0.0
    cooldown: float = 0.0

    def defer(self, seconds):
        """持锁请求可延长响应后的共享冷却；不修改原 float 文件协议。"""
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("共享冷却须为非负有限秒数")
        self.cooldown = max(self.cooldown, float(seconds))


@contextmanager
def coordinated_request(app_id, endpoint, *, directory=None, interval=1.0, timeout=600.0):
    """同账号同接口互斥；成功立即放行，异常冷却，兼容旧版 next_at。"""
    if os.environ.get('STOCK_LINGXING_LIMIT_BACKEND', 'file') == 'database':
        from stock_check.database_limits import request
        with request(app_id, endpoint, interval=interval, timeout=timeout) as permit:
            yield permit
        return
    if os.environ.get('STOCK_LINGXING_LIMIT_BACKEND', 'file') != 'file':
        raise LimitUnavailable('未知领星限流后端，未放行请求')
    permit = RequestPermit()
    directory = directory if directory is not None else os.environ.get("STOCK_LINGXING_LIMIT_DIR")
    if not directory:
        yield permit
        return
    if os.name != "posix":
        raise LimitUnavailable("跨进程领星限流仅支持 Linux")
    import fcntl

    key = hashlib.sha256((str(app_id) + "\0" + endpoint).encode("utf-8")).hexdigest()
    started = time.monotonic()
    deadline = started + timeout
    directory_fd = descriptor = None
    locked = False
    request_failed = False
    try:
        directory_fd = os.open(Path(directory), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptor = os.open(key + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
                             0o660, dir_fd=directory_fd)
        if os.fstat(descriptor).st_uid == os.geteuid():
            os.fchmod(descriptor, 0o660)
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LimitTimeout("共用领星接口排队超时")
                time.sleep(min(0.05, remaining))
        os.lseek(descriptor, 0, os.SEEK_SET)
        raw = os.read(descriptor, 128)
        try:
            next_at = float(raw.decode("ascii")) if raw else 0.0
            if not 0 <= next_at < float("inf"):
                raise ValueError()
        except (UnicodeError, ValueError):
            raise LimitUnavailable("共用领星限流状态损坏") from None
        delay = max(0.0, next_at - time.monotonic())
        if delay > deadline - time.monotonic():
            raise LimitTimeout("共用领星接口排队超时")
        if delay:
            time.sleep(delay)
        if time.monotonic() > deadline:
            raise LimitTimeout("共用领星接口排队超时")
        permit.waited = max(0.0, time.monotonic() - started)

        def stamp(next_at):
            data = ("%.6f" % next_at).encode("ascii")
            os.lseek(descriptor, 0, os.SEEK_SET)
            if os.write(descriptor, data) != len(data):
                raise OSError("incomplete limit state write")
            os.ftruncate(descriptor, len(data))
            os.fsync(descriptor)
        stamp(time.monotonic() + INTERRUPTED_REQUEST_GUARD if interval > 0 else 0.0)
        try:
            yield permit
        except BaseException:
            request_failed = True
            try:
                stamp(time.monotonic() + max(interval, permit.cooldown))
            except OSError:
                
                logger.error("event=stock_limit.cooldown_write_failed")
            raise
        else:
            stamp(time.monotonic() + permit.cooldown if permit.cooldown else 0.0)
    except OSError:
        if request_failed:
            raise
        raise LimitUnavailable("共用领星限流目录或锁文件不可用") from None
    finally:
        if descriptor is not None:
            if locked:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
        if directory_fd is not None:
            os.close(directory_fd)
