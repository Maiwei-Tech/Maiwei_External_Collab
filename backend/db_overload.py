"""See the collaboration README for environment and data scope."""
import logging
from typing import Optional

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

logger = logging.getLogger("portal.db_overload")

MYSQL_STATEMENT_TIMEOUT = 3024  
BUSY_DETAIL = "数据源繁忙，请稍后重试"
RETRY_AFTER_SECONDS = "30"
SQL_HEAD_CHARS = 200


def _mysql_code(exc: OperationalError) -> Optional[int]:
    args = getattr(getattr(exc, "orig", None), "args", None) or ()
    return args[0] if args and isinstance(args[0], int) else None


def _busy_response() -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": BUSY_DETAIL},
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


async def operational_error_handler(request: Request, exc: OperationalError):
    code = _mysql_code(exc)
    if code != MYSQL_STATEMENT_TIMEOUT:
        raise exc
    sql_head = " ".join((exc.statement or "").split())[:SQL_HEAD_CHARS]
    logger.warning("db busy -> 503 %s %s mysql=%s sql=%s",
                   request.method, request.url.path, code, sql_head)
    return _busy_response()


async def pool_timeout_handler(request: Request, exc: PoolTimeoutError):
    logger.warning("db pool exhausted -> 503 %s %s: %s",
                   request.method, request.url.path, str(exc)[:SQL_HEAD_CHARS])
    return _busy_response()


def install(app) -> None:
    app.add_exception_handler(OperationalError, operational_error_handler)
    app.add_exception_handler(PoolTimeoutError, pool_timeout_handler)
