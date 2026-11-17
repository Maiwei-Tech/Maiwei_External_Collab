"""Bounded diagnostics for the two inventory reads; no parameters or stock data."""
from functools import wraps
import logging
import os
import time
import uuid

log = logging.getLogger(__name__)


def measured_read(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        trace = uuid.uuid4().hex
        started = time.monotonic()
        log.info('event=clearance.read_start operation=%s pid=%s trace=%s', fn.__name__, os.getpid(), trace)
        try:
            result = fn(*args, **kwargs)
        except BaseException:
            log.exception('event=clearance.read_failed operation=%s pid=%s trace=%s elapsed_ms=%.1f',
                          fn.__name__, os.getpid(), trace, (time.monotonic()-started)*1000)
            raise
        log.info('event=clearance.read_complete operation=%s pid=%s trace=%s elapsed_ms=%.1f',
                 fn.__name__, os.getpid(), trace, (time.monotonic()-started)*1000)
        return result
    return wrapped
