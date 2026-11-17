"""See the collaboration README for environment and data scope."""
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pydantic import SecretStr
from amz_returns.lwa import LwaTokenClient
from amz_returns.transport import SpApiTransport
from listing.services.sp_api_client import REGION_ENDPOINT


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(value):
    return value.isoformat(timespec="microseconds") + "Z"


def request_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) else None


def quota_delay(headers, now):
    headers = {key.lower(): value for key, value in headers.items()}
    delay = 180
    try:
        rate = float(headers.get("x-amzn-ratelimit-limit", ""))
        if math.isfinite(rate) and rate > 0:
            delay = max(delay, math.ceil(1 / rate))
    except (ValueError, TypeError):
        pass
    retry = headers.get("retry-after")
    if retry:
        try:
            seconds = float(retry)
        except ValueError:
            try:
                seconds = (parsedate_to_datetime(retry).astimezone(timezone.utc).replace(tzinfo=None) - now).total_seconds()
            except (ValueError, TypeError, OverflowError):
                seconds = 0
        if math.isfinite(seconds):
            delay = max(delay, math.ceil(seconds))
    return delay


def query_for(state, shop):
    prefix = "created" if state["mode"] == "created" else "lastUpdated"
    params = {"marketplaceIds": shop.marketplace_id, prefix + "After": iso(state["window_start"]),
              prefix + "Before": iso(state["window_end"]), "maxResultsPerPage": 100,
              "includedData": "PROCEEDS,FULFILLMENT"}
    if state["next_token"]:
        params["paginationToken"] = state["next_token"]
    return params


@dataclass(frozen=True)
class Credentials:
    sp_api_client_id: str
    sp_api_client_secret: SecretStr

    @classmethod
    def load(cls):
        from config import config
        values = (config.get("listing") or {}).get("sp_api") or {}
        if any(not values.get(key) or str(values[key]).startswith("REPLACE_ME") for key in ("client_id", "client_secret")):
            raise RuntimeError("企业订单同步缺少 Amazon LWA 应用凭据")
        return cls(values["client_id"], SecretStr(values["client_secret"]))


class Gateway:
    def __init__(self, http, credentials):
        self.lwa = LwaTokenClient(credentials, http, time.monotonic)
        
        
        self.transport = SpApiTransport(http, max_attempts=1, retry_unauthorized=False)
        self.last_headers = {}
        async def remember(response):
            if response.request.url.path == "/orders/2026-01-01/orders":
                self.last_headers = dict(response.headers)
        http.event_hooks.setdefault("response", []).append(remember)

    async def page(self, state, shop, refresh):
        self.last_headers = {}
        key = str(shop.auth_id)
        async def token():
            return await self.lwa.get_access_token(key, refresh)
        return await self.transport.request(
            "GET", endpoint=REGION_ENDPOINT[shop.region], path="/orders/2026-01-01/orders",
            token_provider=token, invalidate_token=lambda: self.lwa.invalidate(key),
            operation="searchOrders", params=query_for(state, shop),
        )
