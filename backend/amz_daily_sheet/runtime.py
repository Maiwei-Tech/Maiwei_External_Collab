"""仅本进程的停止协调；可恢复的任务和结果仍以数据库为准。"""
from contextlib import contextmanager
from threading import Condition, Event

_stopping = Event()
_condition = Condition()
_active = set()


def start_runtime():
    _stopping.clear()


def request_stop():
    _stopping.set()


def stopping():
    return _stopping.is_set()


@contextmanager
def processing(lane="write"):
    with _condition:
        accepted = lane not in _active and not stopping()
        if accepted:
            _active.add(lane)
    try:
        yield accepted
    finally:
        if accepted:
            with _condition:
                _active.discard(lane)
                _condition.notify_all()


def wait_until_idle(timeout=300):
    with _condition:
        return _condition.wait_for(lambda: not _active, timeout=timeout)
