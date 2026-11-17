"""Cross-server execution guard, using the same database as the sync row."""
from contextlib import contextmanager
import os

from stock_check.database_limits import exclusive, lock_key
from stock_check.stock_limits import LimitTimeout

KEY = lock_key('portal-job-v1', 'clearance-full-inventory')


@contextmanager
def guard():
    if os.environ.get('STOCK_LINGXING_LIMIT_BACKEND', 'file') != 'database':
        yield True
        return
    
    from contextlib import ExitStack
    with ExitStack() as stack:
        try:
            stack.enter_context(exclusive(KEY))
        except LimitTimeout:
            yield False
            return
        yield True
