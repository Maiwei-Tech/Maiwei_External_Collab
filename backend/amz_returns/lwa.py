import asyncio
import math
from collections.abc import Callable

import httpx

from .settings import Settings

_TOKEN_URL = "https://api.amazon.com/auth/o2/token"
_REFRESH_WINDOW_SECONDS = 60


class LwaAuthorizationError(Exception):
    """Raised when Login with Amazon cannot provide a usable access token."""


class LwaTemporaryError(LwaAuthorizationError):
    """Authorization service unavailable; credentials have not been rejected."""


class LwaTokenClient:
    """Caches Login with Amazon access tokens by caller-provided key."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient,
        now: Callable[[], float],
    ) -> None:
        self._client_id = settings.sp_api_client_id
        self._client_secret = settings.sp_api_client_secret
        self._http_client = http_client
        self._now = now
        self._cache: dict[str, tuple[str, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get_access_token(self, cache_key: str, refresh_token: str) -> str:
        cached = self._cached_token(cache_key)
        if cached is not None:
            return cached

        lock = self._locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            cached = self._cached_token(cache_key)
            if cached is not None:
                return cached

            token, expires_at = await self._exchange(refresh_token)
            self._cache[cache_key] = (token, expires_at)
            return token

    def invalidate(self, cache_key: str) -> None:
        self._cache.pop(cache_key, None)

    def _cached_token(self, cache_key: str) -> str | None:
        cached = self._cache.get(cache_key)
        if cached is None:
            return None

        token, expires_at = cached
        if self._now() >= expires_at - _REFRESH_WINDOW_SECONDS:
            return None
        return token

    async def _exchange(self, refresh_token: str) -> tuple[str, float]:
        request_failed = False
        try:
            response = await self._http_client.post(
                _TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                },
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.TimeoutException, httpx.NetworkError):
            raise LwaTemporaryError("LWA temporarily unavailable") from None
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 429 or error.response.status_code >= 500:
                raise LwaTemporaryError("LWA temporarily unavailable") from None
            request_failed = True
        except (httpx.HTTPError, ValueError):
            request_failed = True

        if request_failed:
            raise LwaAuthorizationError("LWA authorization request failed") from None

        if not isinstance(payload, dict):
            raise LwaAuthorizationError("LWA authorization response was invalid")

        token = payload.get("access_token")
        expires_in = payload.get("expires_in")
        if not isinstance(token, str) or not token:
            raise LwaAuthorizationError("LWA authorization response was invalid")
        if (
            isinstance(expires_in, bool)
            or not isinstance(expires_in, int | float)
            or expires_in <= 0
            or not math.isfinite(expires_in)
        ):
            raise LwaAuthorizationError("LWA authorization response was invalid")

        return token, self._now() + expires_in
