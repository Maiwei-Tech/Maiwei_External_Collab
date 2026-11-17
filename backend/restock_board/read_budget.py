"""Bound a snapshot request's SELECT work without changing pooled session state."""
from contextlib import contextmanager
import re
from time import monotonic

from sqlalchemy import event


_TIME_HINT = re.compile(r"MAX_EXECUTION_TIME\(\d+\)", re.IGNORECASE)


@contextmanager
def snapshot_read_budget(conn, seconds=15, statement_ms=8000, timeout_error=None):
    
    
    deadline = monotonic() + seconds

    def remaining_ms():
        remaining = int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise timeout_error or RuntimeError("Snapshot read budget exhausted")
        return remaining

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        remaining = min(statement_ms, remaining_ms())
        if statement.lstrip().upper().startswith("SELECT"):
            def limit_hint(match):
                old_limit = int(re.search(r"\d+", match.group()).group())
                return f"MAX_EXECUTION_TIME({min(old_limit or remaining, remaining)})"
            if _TIME_HINT.search(statement):
                statement = _TIME_HINT.sub(limit_hint, statement)
            else:
                statement = re.sub(r"\bSELECT\b", f"SELECT /*+ MAX_EXECUTION_TIME({remaining}) */",
                                   statement, count=1, flags=re.IGNORECASE)
        return statement, parameters

    event.listen(conn, "before_cursor_execute", before_execute, retval=True)
    try:
        yield remaining_ms
        remaining_ms()
    finally:
        event.remove(conn, "before_cursor_execute", before_execute)
