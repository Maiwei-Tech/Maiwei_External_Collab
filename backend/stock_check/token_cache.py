"""领星令牌的进程内缓存；不保存库存、不落盘、不输出凭据。"""
import hashlib
import json
import math
import threading
import time

from stock_check.timing import observe


class _Slot:
    def __init__(self):
        self.lock = threading.Lock()
        self.token = None
        self.expires_at = 0.0


def cache_key(app_id, app_secret, proxy, expected_egress):
    values = json.dumps([app_id, app_secret, proxy, expected_egress],
                        ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(values).digest()


class TokenCache:
    """每个配置独立互斥；TTL 从取令牌前计时，扣除安全余量。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._slots = {}

    def discard(self, key, rejected_token):
        with self._lock:
            slot = self._slots.get(key)
        if slot is not None:
            with slot.lock:
                if slot.token == rejected_token:
                    slot.token, slot.expires_at = None, 0.0

    def get(self, key, fetch, rejected_token=None):
        with self._lock:
            slot = self._slots.setdefault(key, _Slot())
        with observe('lingxing_token', 'cache') as metric:
            with slot.lock:
                now = time.monotonic()
                
                if slot.token and now < slot.expires_at and slot.token != rejected_token:
                    metric['hit'] = 1
                    return slot.token
                slot.token, slot.expires_at = None, 0.0
                metric['refresh' if rejected_token is not None else 'miss'] = 1
                token, expires_in = fetch()
                try:
                    ttl = float(expires_in) if not isinstance(expires_in, bool) else 0.0
                except (TypeError, ValueError, OverflowError):
                    ttl = 0.0
                
                if math.isfinite(ttl) and ttl > 0:
                    expires_at = now + ttl - min(60.0, ttl / 10.0)
                    if time.monotonic() < expires_at:
                        slot.token, slot.expires_at = token, expires_at
                        return token
                metric['uncacheable'] = 1
                return token
