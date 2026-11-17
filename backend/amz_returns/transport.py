from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

TokenProvider = Callable[[], Awaitable[str]]
TokenInvalidator = Callable[[], None]




_REPEATABLE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SpApiRequestError(Exception):
    def __init__(
        self,
        *,
        status_code: int | None,
        request_id: str | None,
        operation: str,
        amazon_code: str | None = None,
        amazon_message: str | None = None,
        amazon_messages: tuple[str, ...] = (),
    ) -> None:
        self.status_code = status_code
        self.request_id = request_id
        self.operation = operation
        self.amazon_code = amazon_code
        
        
        
        
        self.amazon_messages = amazon_messages or (
            (amazon_message,) if amazon_message else ()
        )
        self.amazon_message = amazon_message or (
            " | ".join(self.amazon_messages)[:1000] or None
        )
        amazon_detail = ""
        if amazon_code or self.amazon_message:
            amazon_detail = (
                f", amazon_code={amazon_code}, amazon_message={self.amazon_message}"
            )
        super().__init__(
            f"SP-API {operation} failed (status={status_code}, request_id={request_id}"
            f"{amazon_detail})"
        )


class SpApiTransport:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_attempts: int = 3,
        retry_unauthorized: bool = True,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._http = http
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._retry_unauthorized = retry_unauthorized

    async def request(
        self,
        method: str,
        *,
        endpoint: str,
        path: str,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
        operation: str,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> httpx.Response:
        base_url = _validate_endpoint(endpoint)
        if not path.startswith("/"):
            raise ValueError("path must start with /")

        repeatable = method.upper() in _REPEATABLE_METHODS
        refreshed = False
        attempts = 0
        while True:
            token = await token_provider()
            try:
                response = await self._http.request(
                    method,
                    f"{base_url}{path}",
                    params=params,
                    json=json,
                    headers={"x-amz-access-token": token},
                )
            except (httpx.TimeoutException, httpx.NetworkError):
                
                
                
                
                
                if not repeatable:
                    raise SpApiRequestError(
                        status_code=None, request_id=None, operation=operation
                    ) from None
                attempts += 1
                if attempts < self._max_attempts:
                    await self._sleep(float(2 ** (attempts - 1)))
                    continue
                raise SpApiRequestError(
                    status_code=None, request_id=None, operation=operation
                ) from None

            if 200 <= response.status_code < 300:
                return response
            if response.status_code == 401 and not refreshed and self._retry_unauthorized:
                invalidate_token()
                refreshed = True
                continue
            
            
            
            if response.status_code == 429 or (
                response.status_code >= 500 and repeatable
            ):
                attempts += 1
                if attempts < self._max_attempts:
                    await self._sleep(_retry_delay(response, attempts))
                    continue
            amazon_code, amazon_messages = _amazon_error(response)
            raise SpApiRequestError(
                status_code=response.status_code,
                request_id=_request_id(response.headers),
                operation=operation,
                amazon_code=amazon_code,
                amazon_messages=amazon_messages,
            )


def _validate_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str):
        raise ValueError("endpoint must be HTTPS")
    try:
        parsed = urlsplit(endpoint)
        _ = parsed.port
    except ValueError:
        raise ValueError("endpoint must be valid HTTPS") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("endpoint must be HTTPS without credentials or query")
    return endpoint.rstrip("/")


def _retry_delay(response: httpx.Response, attempts: int) -> float:
    value = response.headers.get("Retry-After")
    if value is not None:
        try:
            delay = float(value)
        except ValueError:
            delay = 0
        if math.isfinite(delay) and delay > 0:
            return delay
    return float(2 ** (attempts - 1))


def _request_id(headers: Mapping[str, Any]) -> str | None:
    for name, value in headers.items():
        if name.casefold() == "x-amzn-requestid" and isinstance(value, str):
            return value
    return None


def _amazon_error(response: httpx.Response) -> tuple[str | None, tuple[str, ...]]:
    """Collect every error Amazon returned, real causes before advisories.

    Amazon happily puts a ``WARNING:`` line first and the actual ``ERROR:``
    second. Reading only the first entry hides why the call was rejected.
    """
    try:
        payload = response.json()
    except ValueError:
        return None, ()
    if not isinstance(payload, Mapping):
        return None, ()
    errors = payload.get("errors")
    if not isinstance(errors, list):
        return None, ()
    entries = [entry for entry in errors if isinstance(entry, Mapping)]
    if not entries:
        return None, ()
    messages = [
        text
        for text in (_safe_amazon_text(entry.get("message"), 1000) for entry in entries)
        if text
    ]
    ranked = tuple(sorted(messages, key=_is_advisory))
    return _safe_amazon_text(entries[0].get("code"), 100), ranked


def _is_advisory(message: str) -> bool:
    return message.upper().startswith("WARNING")


def _safe_amazon_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:limit] or None
