"""通用进程内 TTL 缓存(线程安全)。

用途:门户热路径里「全局、低频变更」的数据 —— 菜单 ACL maps、BI 看板 summary
等。同步端点跑在 40 线程池里,会并发读写,故加锁。

设计同 sku_board/cache.py(内存 TTL + LRU,零新依赖),但增强:
- 线程安全(threading.Lock)
- 支持按 key 失效(admin 改配置后立即生效,不必等 TTL)
- 多实例:不同数据域各建一个 TTLCache,避免 key 串味

多 worker 说明:每个进程独立持有一份(各自冷启动预热)。对「全局低频」数据
(菜单 ACL、看板汇总)完全可接受 —— 最坏是 N 个进程各重算一次。
"""
from __future__ import annotations

import functools
import hashlib
import json
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar
from typing import Any, Callable, Hashable, Optional

from sqlalchemy import text


_REGISTERED_ENDPOINT_CACHES: list["TTLCache"] = []
endpoint_cache_scope: ContextVar[Optional[str]] = ContextVar("endpoint_cache_scope", default=None)


class _Inflight(threading.Event):
    """同 key 进行中的计算;失败时带上异常,让正在等的请求直接失败而不是再跑一遍。"""

    error: Optional[BaseException] = None


class TTLCache:
    def __init__(self, ttl: float = 60.0, max_entries: int = 512):
        self.ttl = ttl
        self.max_entries = max_entries
        self._store: "OrderedDict[Hashable, tuple[float, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        self._inflight: dict[Hashable, _Inflight] = {}
        self.hits = 0
        self.misses = 0

    def get_or_set(self, key: Hashable, factory: Callable[[], Any]) -> Any:
        """命中且未过期则返回缓存,否则同 key 只跑一次 factory 写回。

        factory 在锁外执行(可能是慢 DB 查询)。并发 miss 时,同 key 请求
        等待首个 factory 写入缓存;不同 key 仍可并行计算。
        首个 factory 抛错时,正在等的同 key 请求拿同一个异常失败,不再逐个重跑
        (库过载时每次重跑都是一条 30 秒的慢查询);失败不缓存,之后的新请求照常重算。
        """
        owner_event = None
        while True:
            now = time.monotonic()
            with self._lock:
                entry = self._store.get(key)
                if entry is not None and now - entry[0] < self.ttl:
                    self._store.move_to_end(key)
                    self.hits += 1
                    return entry[1]
                event = self._inflight.get(key)
                if event is None:
                    owner_event = _Inflight()
                    self._inflight[key] = owner_event
                    break
            event.wait()
            if event.error is not None:
                raise event.error

        try:
            value = factory()
        except Exception as exc:
            owner_event.error = exc
            with self._lock:
                if self._inflight.get(key) is owner_event:
                    self._inflight.pop(key, None)
            owner_event.set()
            raise

        now = time.monotonic()

        with self._lock:
            self._store[key] = (now, value)
            self.misses += 1
            
            while self._store:
                oldest = next(iter(self._store))
                if now - self._store[oldest][0] >= self.ttl:
                    self._store.popitem(last=False)
                else:
                    break
            
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
            if self._inflight.get(key) is owner_event:
                self._inflight.pop(key, None)
        owner_event.set()
        return value

    def invalidate(self, key: Optional[Hashable] = None) -> None:
        """key=None 清空整个缓存;否则只删该 key。"""
        with self._lock:
            if key is None:
                self._store.clear()
            else:
                self._store.pop(key, None)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": (self.hits / total) if total else 0.0,
            "size": len(self._store),
        }



_ENDPOINT_KEY_EXCLUDE = frozenset({"current_user", "db", "request", "response"})


_SHARED_ENDPOINT_CACHE_TABLE = "mwkj2_endpoint_response_cache"
_SHARED_MISS = object()


def _shared_endpoint_get(db, cache_key: str) -> Any:
    from datetime import datetime

    try:
        row = db.execute(text(f"""
            SELECT payload
            FROM {_SHARED_ENDPOINT_CACHE_TABLE}
            WHERE cache_key = :cache_key AND expires_at > :now
        """), {"cache_key": cache_key, "now": datetime.now()}).mappings().first()
    except Exception:
        db.rollback()
        return _SHARED_MISS
    return json.loads(row["payload"]) if row else _SHARED_MISS


def _shared_endpoint_put(db, cache_key: str, endpoint_name: str, ttl: float, value: Any) -> None:
    from datetime import datetime, timedelta

    params = {
        "cache_key": cache_key,
        "endpoint_name": endpoint_name,
        "payload": json.dumps(value, ensure_ascii=False, default=str),
        "expires_at": datetime.now() + timedelta(seconds=ttl),
        "updated_at": datetime.now(),
    }
    try:
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            sql = f"""
                INSERT INTO {_SHARED_ENDPOINT_CACHE_TABLE}
                    (cache_key, endpoint_name, payload, expires_at, updated_at)
                VALUES (:cache_key, :endpoint_name, :payload, :expires_at, :updated_at)
                ON CONFLICT (cache_key) DO UPDATE SET
                    endpoint_name = EXCLUDED.endpoint_name,
                    payload = EXCLUDED.payload,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = EXCLUDED.updated_at
            """
        elif dialect == "mysql":
            sql = f"""
                INSERT INTO {_SHARED_ENDPOINT_CACHE_TABLE}
                    (cache_key, endpoint_name, payload, expires_at, updated_at)
                VALUES (:cache_key, :endpoint_name, :payload, :expires_at, :updated_at)
                ON DUPLICATE KEY UPDATE
                    endpoint_name = VALUES(endpoint_name), payload = VALUES(payload),
                    expires_at = VALUES(expires_at), updated_at = VALUES(updated_at)
            """
        else:
            db.execute(text(f"DELETE FROM {_SHARED_ENDPOINT_CACHE_TABLE} WHERE cache_key = :cache_key"), params)
            sql = f"""
                INSERT INTO {_SHARED_ENDPOINT_CACHE_TABLE}
                    (cache_key, endpoint_name, payload, expires_at, updated_at)
                VALUES (:cache_key, :endpoint_name, :payload, :expires_at, :updated_at)
            """
        db.execute(text(sql), params)
        db.commit()
    except Exception:
        db.rollback()


def invalidate_shared_endpoint_caches(db) -> int:
    try:
        result = db.execute(text(f"DELETE FROM {_SHARED_ENDPOINT_CACHE_TABLE}"))
        db.commit()
        return int(result.rowcount or 0)
    except Exception:
        db.rollback()
        return 0


def cached_endpoint(
    ttl: float = 600.0, max_entries: int = 512, *, shared: bool = False,
    share_admin: bool = True, version: Optional[str] = None,
) -> Callable:
    """装饰「同步只读」FastAPI 端点,按 (函数名, 用户身份, 范围, 其余入参) 缓存返回值。

    用法 —— 放在 `@router.get(...)` 与 `def` 之间:

        @router.get("/gmv")
        @cached_endpoint(ttl=600)
        def gmv(year: int, current_user=Depends(...), db=Depends(...)): ...

    机制:`functools.wraps` 设 `__wrapped__`,FastAPI 的 `inspect.signature` 透传原签名
    → 依赖注入与 query 校验完好;运行期 FastAPI 以关键字实参调用,wrapper 收进 **kwargs,
    据此构 key(排除 current_user/db/request/response)。默认管理员共用全量范围缓存;
    返回个人身份等账号数据的端点须设 share_admin=False,按 (.id, role.code) 隔离。

    适用面 —— 仅 GET 只读、按 (用户 scope + 入参) 确定性返回的端点。注意:
    - 抛异常的请求不写缓存(factory 抛错,get_or_set 不存)。
    - 端点内部 try/except 吞错返回的兜底值会被缓存 ttl 秒(对分析类可接受)。
    - 每个端点独立一份 cache(独立 TTL/容量,key 不串);`fn._endpoint_cache` 暴露 stats。
    默认每个 worker 各持一份进程缓存；``shared=True`` 时额外读写 Portal 主库共享缓存，
    让相同权限范围的请求跨 worker 复用。
    ``version`` 可在业务规则变更时隔离共享缓存；未指定时保持原缓存键。
    """
    def deco(fn: Callable) -> Callable:
        cache = TTLCache(ttl=ttl, max_entries=max_entries)
        _REGISTERED_ENDPOINT_CACHES.append(cache)

        @functools.wraps(fn)
        def wrapper(**kwargs):
            cu = kwargs.get("current_user")
            uid = getattr(cu, "id", None)
            role_code = getattr(getattr(cu, "role", None), "code", None)
            identity = (uid, role_code) if not share_admin else (
                "admin" if role_code == "admin" else uid
            )
            keyparts = {k: v for k, v in kwargs.items() if k not in _ENDPOINT_KEY_EXCLUDE}
            key = (fn.__name__, identity, endpoint_cache_scope.get(), json.dumps(keyparts, sort_keys=True, default=str))
            
            if version is not None:
                key = (*key, version)

            def load():
                db = kwargs.get("db")
                shared_key = hashlib.sha256(
                    json.dumps(key, ensure_ascii=False, default=str).encode("utf-8")
                ).hexdigest()
                if shared and db is not None:
                    cached = _shared_endpoint_get(db, shared_key)
                    if cached is not _SHARED_MISS:
                        return cached
                value = fn(**kwargs)
                if shared and db is not None:
                    _shared_endpoint_put(db, shared_key, fn.__name__, ttl, value)
                return value

            return cache.get_or_set(key, load)

        wrapper._endpoint_cache = cache  
        return wrapper

    return deco


def invalidate_all_endpoint_caches() -> int:
    """Clear all process-local endpoint TTL caches and return cache count."""
    for cache in _REGISTERED_ENDPOINT_CACHES:
        cache.invalidate()
    return len(_REGISTERED_ENDPOINT_CACHES)
