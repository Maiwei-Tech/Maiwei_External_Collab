"""See the collaboration README for environment and data scope."""
import contextvars
import logging
import os
import time

from sqlalchemy import event
from sqlalchemy.engine import Engine
from log_viewer import telemetry

logger = logging.getLogger("portal.slowsql")



SQL_TEXT_MAX_CHARS = 2000

_installed = False


_sql_context: contextvars.ContextVar[str] = contextvars.ContextVar(
    "portal_sql_context", default=""
)


def set_sql_context(label: str):
    """打上执行上下文标签,返回 token。调用方负责在结束时 reset_sql_context(token)。"""
    return _sql_context.set(label or "")


def reset_sql_context(token) -> None:
    """还原上一层标签。token 为 None 时静默跳过,便于调用方写 finally。"""
    if token is not None:
        try:
            _sql_context.reset(token)
        except ValueError:
            
            
            pass


def current_sql_context() -> str:
    return _sql_context.get()


def format_slow_sql(dur_ms: float, statement: str, ctx: str):
    """构造日志的 (format, args),供 logger.warning(*) 延迟格式化。

    返回 tuple 而不是成品字符串,是为了保持 logging 的惰性格式化语义
    (阈值以下根本不会走到这里,但 handler 级别过滤仍可能跳过格式化)。
    """
    sql = " ".join((statement or "").split())  
    if len(sql) > SQL_TEXT_MAX_CHARS:
        sql = sql[:SQL_TEXT_MAX_CHARS] + "…"
    if ctx:
        return "SLOW SQL %.0fms ctx=%s: %s", (dur_ms, ctx, sql)
    return "SLOW SQL %.0fms: %s", (dur_ms, sql)


def init_slow_query_logging(threshold_ms=None) -> None:
    """给 Engine 基类挂 before/after cursor 事件,慢查询记 WARNING。幂等。"""
    global _installed
    if _installed:
        return
    if threshold_ms is None:
        try:
            threshold_ms = float(os.environ.get("SLOW_SQL_MS", "200"))
        except (TypeError, ValueError):
            threshold_ms = 200.0
    if threshold_ms <= 0:
        return  

    @event.listens_for(Engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        context._slow_sql_start = time.monotonic()

    @event.listens_for(Engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        start = getattr(context, "_slow_sql_start", None)
        if start is None:
            return
        dur_ms = (time.monotonic() - start) * 1000.0
        if dur_ms < threshold_ms:
            return
        try:
            request = telemetry.request_context()
            ctx = current_sql_context()
            if request:
                ctx = f"{request['method']} {request['route']}"
            fmt, args = format_slow_sql(dur_ms, statement, ctx)
            fields = dict(request or {})
            if not request and ctx.startswith("job:"):
                fields["job"] = ctx[4:]
            logger.warning(fmt + " obs=%s", *args, telemetry.event(
                "slow_sql", duration_ms=round(dur_ms, 3), threshold_ms=threshold_ms,
                fingerprint=telemetry.sql_fingerprint(statement),
                dialect=conn.dialect.name, **fields,
            ))
        except Exception:
            pass

    _installed = True
