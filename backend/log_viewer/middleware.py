"""log_viewer.middleware — 每个 HTTP 请求记一行访问日志的纯 ASGI 中间件。

**必须是纯 ASGI**(不能用 @app.middleware("http") / BaseHTTPMiddleware),
否则会把响应 body 读进队列再发,破坏 prompt_gen 的 NDJSON 流式返回。
照搬 main.py 里 SlidingRefreshMiddleware 的纯 ASGI 写法:只包 send 抓 status,
不缓冲任何 body chunk。

记录:METHOD path -> status 耗时ms user=<id>;并捕获内层未处理异常,把栈写进日志后
原样 re-raise(交给 Starlette ServerErrorMiddleware 出 500)。

整段对「记日志」本身的失败做 try/except 兜底,绝不影响请求处理。
"""
import logging
import time

from auth.utils import decode_access_token
from log_viewer import metrics
from log_viewer.slow_query import reset_sql_context, set_sql_context
from log_viewer import telemetry

logger = logging.getLogger("portal.access")


_SKIP_PREFIXES = ("/api/usage-analytics/track", "/api/admin/logs")
















_ANON_USER_PREFIX = "/api/suggestions"
_ANON_USER_METHODS = ("POST", "GET")


def _extract_user_id(scope) -> str:
    """best-effort 从 Authorization: Bearer 解出 user_id;失败返回 '-',绝不抛。"""
    try:
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                raw = value.decode("latin-1")
                if raw.lower().startswith("bearer "):
                    payload = decode_access_token(raw[7:].strip())
                    if payload:
                        return str(payload.get("sub") or "-")
                return "-"
    except Exception:
        pass
    return "-"


def _user_for_log(scope, method: str, path: str) -> str:
    """匿名建议的提交/点赞(POST)与看板/附件回读(GET)不记录用户;其余照常解析。"""
    if method in _ANON_USER_METHODS and path.startswith(_ANON_USER_PREFIX):
        return "-"
    return _extract_user_id(scope)


class RequestLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "")
        path = scope.get("path", "")
        should_log = not any(path.startswith(p) for p in _SKIP_PREFIXES)

        status_holder = {"code": 0}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = message.get("status", 0)
            await send(message)

        start = time.monotonic()
        baseline_token = telemetry.begin_request(scope)
        request_id = telemetry.request_context()["request_id"]

        def observation(status, duration, outcome):
            return telemetry.event(
                "request", request_id=request_id, method=telemetry.method_name(method),
                route=telemetry.route_template(scope), status=status,
                duration_ms=round(duration, 3), outcome=outcome,
            )
        
        
        sql_ctx_token = set_sql_context(f"{method} {path}")
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            
            dur = (time.monotonic() - start) * 1000.0
            metrics.record(method, telemetry.route_template(scope), 500, dur)
            try:
                logger.exception(
                    "%s %s -> 500 %dms user=%s [unhandled] obs=%s",
                    method, path, int(dur), _user_for_log(scope, method, path),
                    observation(500, dur, "unhandled"),
                )
            except Exception:
                pass
            raise
        finally:
            reset_sql_context(sql_ctx_token)
            telemetry.end_request(baseline_token)

        dur = (time.monotonic() - start) * 1000.0
        metrics.record(method, telemetry.route_template(scope), status_holder["code"], dur)
        if should_log:
            try:
                logger.info(
                    "%s %s -> %s %dms user=%s obs=%s",
                    method, path, status_holder["code"], int(dur), _user_for_log(scope, method, path),
                    observation(status_holder["code"], dur, "completed"),
                )
            except Exception:
                pass
