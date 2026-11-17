"""Content-type aware gzip middleware for FastAPI responses."""
from __future__ import annotations

from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send


DEFAULT_COMPRESSIBLE_TYPES = (
    "text/",
    "application/json",
    "application/problem+json",
    "application/javascript",
    "application/x-javascript",
    "application/xml",
    "application/xhtml+xml",
    "image/svg+xml",
)
DEFAULT_EXCLUDED_TYPES = (
    "application/x-ndjson",
    "text/event-stream",
)


def _normalize_content_type(value: str) -> str:
    return (value or "").split(";", 1)[0].strip().lower()


def _matches(content_type: str, patterns: Iterable[str]) -> bool:
    for pattern in patterns:
        normalized = pattern.lower()
        if normalized.endswith("/"):
            if content_type.startswith(normalized):
                return True
        elif normalized.startswith("+"):
            if content_type.endswith(normalized):
                return True
        elif content_type == normalized:
            return True
    return False


class _SelectiveGZipResponder(GZipResponder):
    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int,
        *,
        compresslevel: int,
        compressible_types: Iterable[str],
        excluded_types: Iterable[str],
    ) -> None:
        super().__init__(app, minimum_size, compresslevel=compresslevel)
        self.compressible_types = tuple(compressible_types)
        self.excluded_types = tuple(excluded_types)
        self._passthrough = False

    def _should_compress(self, content_type: str) -> bool:
        if not content_type:
            return False
        if _matches(content_type, self.excluded_types):
            return False
        if content_type.endswith("+json") or content_type.endswith("+xml"):
            return True
        return _matches(content_type, self.compressible_types)

    async def send_with_compression(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = Headers(raw=message["headers"])
            content_type = _normalize_content_type(headers.get("content-type", ""))
            
            
            
            
            self._passthrough = ("content-encoding" in headers or message["status"] == 206
                                 or not self._should_compress(content_type))
        if self._passthrough:
            await self.send(message)
            return
        await super().send_with_compression(message)


class SelectiveGZipMiddleware:
    """Gzip only response content types that benefit from compression."""

    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 1024,
        compresslevel: int = 6,
        compressible_types: Iterable[str] = DEFAULT_COMPRESSIBLE_TYPES,
        excluded_types: Iterable[str] = DEFAULT_EXCLUDED_TYPES,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel
        self.compressible_types = tuple(compressible_types)
        self.excluded_types = tuple(excluded_types)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if "gzip" not in headers.get("accept-encoding", "").lower():
            await self.app(scope, receive, send)
            return

        responder = _SelectiveGZipResponder(
            self.app,
            self.minimum_size,
            compresslevel=self.compresslevel,
            compressible_types=self.compressible_types,
            excluded_types=self.excluded_types,
        )
        await responder(scope, receive, send)
