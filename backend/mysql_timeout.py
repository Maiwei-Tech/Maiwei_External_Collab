"""See the collaboration README for environment and data scope."""
import logging

from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

MYSQL_QUERY_TIMEOUT = 3024

_logger = logging.getLogger("portal.access")


def is_mysql_query_timeout(exc: BaseException) -> bool:
    args = getattr(getattr(exc, "orig", None), "args", None) or ()
    return bool(args) and args[0] == MYSQL_QUERY_TIMEOUT


async def _handle_operational_error(request, exc):
    if not is_mysql_query_timeout(exc):
        raise exc
    _logger.warning("%s %s -> 503 [mysql-3024] 查询超过数据库执行时限被终止",
                    request.method, request.url.path)
    return JSONResponse(status_code=503, content={"detail": "数据查询超时，请稍后重试"},
                        headers={"Retry-After": "30"})


def install(app) -> None:
    app.add_exception_handler(OperationalError, _handle_operational_error)
