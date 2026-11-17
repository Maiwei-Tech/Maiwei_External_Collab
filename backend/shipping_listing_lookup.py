"""Bounded, read-only Listing lookup for shipping codes missing from the mirror.

Callers authorize the shop/SKUs first and decide how candidates match their existing
identity. This module never modifies the mirror or replaces a known code.
"""
from contextlib import contextmanager
import math
import os
import threading
import time

import requests
from requests.adapters import HTTPAdapter

from stock_check.core.stock_lingxing import (
    API_DOMAIN, EGRESS_PROBE_URL, TOKEN_PATH, generate_sign, parse_egress_ip,
)
from stock_check.settings import _lingxing_credentials
from stock_check.stock_limits import coordinated_request
from stock_check.token_cache import cache_key


LISTING_PATH = "/erp/sc/data/mws/listing"
BATCH_SIZE = 10
MAX_SKUS = 300
MAX_REQUESTS = 30
PAGE_SIZE = 100
MAX_SECONDS = 20.0
_token_lock = threading.Lock()
_tokens = {}


class LookupUnavailable(RuntimeError):
    pass


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LookupUnavailable("领星链接核查超时，请稍后重试")
    return remaining


class _Transport:
    def __init__(self, deadline, client=None):
        self.deadline = deadline
        self.directory = getattr(client, "_limit_directory", None) or os.getenv("STOCK_LINGXING_LIMIT_DIR")
        if not self.directory and os.getenv("STOCK_LINGXING_LIMIT_BACKEND", "file") != "database":
            raise LookupUnavailable("领星共享限流未配置，暂未核查链接")
        if client is not None:
            self.app_id, self.token = client.app_id, client.token
            proxies = dict(client.session.proxies)
        else:
            from config import config
            self.app_id, secret = _lingxing_credentials(os.environ, config)
            proxy = os.getenv("LINGXING_SOCKS_PROXY", "").strip()
            expected = os.getenv("STOCK_QUERY_EXPECTED_EGRESS", "").strip()
            if not proxy.startswith(("socks5h://", "socks5://")) or not expected:
                raise LookupUnavailable("领星查询出口未配置，暂未核查链接")
            proxies = {"http": proxy, "https": proxy}
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.proxies = proxies
        self.session.mount("https://", HTTPAdapter(max_retries=0))
        try:
            if client is None:
                probe = self._http("GET", EGRESS_PROBE_URL)
                if parse_egress_ip(probe) != expected:
                    raise LookupUnavailable("领星查询出口不匹配，暂未核查链接")
                self.token = self._token(secret, proxy, expected)
        except Exception:
            self.close()
            raise

    def close(self):
        self.session.close()

    def _http(self, method, url, **kwargs):
        remaining = _remaining(self.deadline)
        response = self.session.request(method, url, timeout=(min(2.0, remaining / 2), min(6.0, remaining / 2)), **kwargs)
        response.raise_for_status()
        payload = response.json()
        _remaining(self.deadline)
        if not isinstance(payload, dict):
            raise LookupUnavailable("领星链接响应不完整，请稍后重试")
        return payload

    @contextmanager
    def _permit(self, path):
        with coordinated_request(self.app_id, path, directory=self.directory,
                                 timeout=_remaining(self.deadline)) as permit:
            _remaining(self.deadline)
            yield permit

    def _token(self, secret, proxy, expected):
        key = cache_key(self.app_id, secret, proxy, expected)
        if not _token_lock.acquire(timeout=_remaining(self.deadline)):
            raise LookupUnavailable("领星令牌核查繁忙，请稍后重试")
        try:
            token, expiry = _tokens.get(key, (None, 0))
            if token and time.monotonic() < expiry:
                return token
            with self._permit(TOKEN_PATH):
                started = time.monotonic()
                body = self._http("POST", API_DOMAIN + TOKEN_PATH,
                                  data={"appId": self.app_id, "appSecret": secret})
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            token = body.get("access_token") or data.get("access_token")
            if not isinstance(token, str) or not token:
                raise LookupUnavailable("领星授权暂不可用，请稍后重试")
            ttl = data.get("expires_in")
            if type(ttl) in (int, float) and math.isfinite(ttl) and ttl > 60:
                if len(_tokens) >= 4:
                    _tokens.clear()
                _tokens[key] = (token, started + ttl - 60)
            return token
        finally:
            _token_lock.release()

    def query(self, body):
        with self._permit(LISTING_PATH) as permit:
            public = {"access_token": self.token, "app_key": self.app_id, "timestamp": int(time.time())}
            payload = self._http("POST", API_DOMAIN + LISTING_PATH,
                params={**public, "sign": generate_sign({**public, **body}, self.app_id)}, json=body)
            if type(payload.get("code")) is bool or payload.get("code") not in (0, "0"):
                if str(payload.get("code")) in ("103", "3001008"):
                    permit.defer(1.0)
                raise LookupUnavailable("领星链接核查失败，请稍后重试")
            return payload


def _result(status, candidates=(), message=""):
    return {"status": status, "candidates": list(candidates), "message": message}


def lookup_listings(sid, skus, *, client=None, timeout=MAX_SECONDS):
    """Return each requested SKU's candidates after complete, exact shop lookup.

    found/missing mean the entire ten-SKU group was read successfully; unavailable
    means attempted but failed; not_checked means the shared budget stopped work.
    An existing stock Lingxing client can supply its token/proxy, without its long
    retry loop. The supplied client is never closed or mutated.
    """
    if isinstance(skus, (str, bytes)):
        raise ValueError("SKU 必须是列表")
    wanted = list(dict.fromkeys(skus))
    if (not str(sid).isdigit() or int(sid) <= 0 or len(wanted) > MAX_SKUS or
            any(not isinstance(sku, str) or not sku.strip() for sku in wanted)):
        raise ValueError("店铺或 SKU 范围无效")
    sid = str(int(sid))
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("核查时间预算无效")
    results = {sku: _result("not_checked", message="本次尚未查询，请重新核查") for sku in wanted}
    if not wanted:
        return results
    unique = list(dict.fromkeys(sku.strip() for sku in wanted))
    deadline = time.monotonic() + min(timeout, MAX_SECONDS)
    transport, requests_used = None, 0
    try:
        transport = _Transport(deadline, client)
        for start in range(0, len(unique), BATCH_SIZE):
            batch = unique[start:start + BATCH_SIZE]
            keys = set(batch)
            originals = [sku for sku in wanted if sku.strip() in keys]
            if requests_used >= MAX_REQUESTS or time.monotonic() >= deadline:
                for sku, result in results.items():
                    if result["status"] == "not_checked":
                        results[sku] = _result("not_checked", message="本次核查预算已用完，尚未查询")
                break
            candidates = {key: set() for key in keys}
            offset, expected_total, seen_pages = 0, None, set()
            try:
                while True:
                    if requests_used >= MAX_REQUESTS:
                        raise LookupUnavailable("领星链接结果超过本次核查范围，请缩小范围后重试")
                    _remaining(deadline)
                    requests_used += 1
                    body = transport.query({"sid": sid, "search_field": "sku", "search_value": batch,
                        "exact_search": 1, "is_pair": 1, "is_delete": 0,
                        "offset": offset, "length": PAGE_SIZE})
                    rows, total = body.get("data"), body.get("total")
                    if (not isinstance(rows, list) or type(total) is not int or total < 0 or
                            len(rows) > PAGE_SIZE or offset + len(rows) > total or
                            expected_total is not None and total != expected_total or
                            not rows and offset < total):
                        raise LookupUnavailable("领星链接分页不完整，请稍后重试")
                    expected_total = total
                    page_keys = []
                    for row in rows:
                        if not isinstance(row, dict):
                            raise LookupUnavailable("领星链接数据不完整，请稍后重试")
                        key = str(row.get("local_sku") or "").strip()
                        source_sid = str(row.get("sid") or "")
                        if not source_sid.isdigit() or str(int(source_sid)) != sid or key not in keys:
                            raise LookupUnavailable("领星返回的店铺或本地 SKU 不匹配，未采用该结果")
                        value = tuple(str(row.get(field) or "").strip()
                                      for field in ("asin", "seller_sku", "fnsku"))
                        page_keys.append((key, *value, str(row.get("is_delete"))))
                        if str(row.get("is_delete")) == "1":
                            continue
                        if str(row.get("is_delete")) != "0":
                            raise LookupUnavailable("领星链接删除状态不明，请稍后重试")
                        candidates[key].add(value)
                    fingerprint = tuple(page_keys)
                    if rows and fingerprint in seen_pages:
                        raise LookupUnavailable("领星链接分页重复，未采用不完整结果")
                    seen_pages.add(fingerprint)
                    offset += len(rows)
                    if offset == total:
                        break
                for sku in originals:
                    values = [dict(zip(("asin", "msku", "fnsku"), value))
                              for value in sorted(candidates[sku.strip()])]
                    results[sku] = _result("found" if values else "missing", values,
                        "" if values else "领星未找到该店铺已配对的有效链接")
            except Exception as error:
                message = str(error) if isinstance(error, LookupUnavailable) else "领星链接核查失败，请稍后重试"
                for sku in originals:
                    results[sku] = _result("unavailable", message=message)
                break
    except Exception as error:
        message = str(error) if isinstance(error, LookupUnavailable) else "领星链接核查暂不可用，请稍后重试"
        for sku in wanted:
            results[sku] = _result("unavailable", message=message)
    finally:
        if transport is not None:
            transport.close()
    return results
