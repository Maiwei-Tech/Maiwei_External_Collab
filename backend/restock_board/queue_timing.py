"""Queue phase observations; no parameters, business payloads or database access."""
from contextlib import contextmanager
import logging
import os
from pathlib import Path
from time import perf_counter

from log_viewer.telemetry import event, request_context


def _rss_bytes():
    try:
        for line in Path('/proc/self/status').read_text(encoding='ascii').splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


@contextmanager
def queue_phase(phase):
    started = perf_counter()
    counts = {}

    def emit(status):
        try:
            logging.getLogger('portal.baseline').info('obs=%s', event(
                'ops_queue_phase', phase=phase, status=status, pid=os.getpid(),
                duration_ms=round((perf_counter() - started) * 1000, 2),
                rss_bytes=_rss_bytes(), **(request_context() or {}), **counts))
        except Exception:
            
            pass

    emit('started')
    try:
        yield counts
    except BaseException:
        emit('failed')
        raise
    else:
        emit('completed')
