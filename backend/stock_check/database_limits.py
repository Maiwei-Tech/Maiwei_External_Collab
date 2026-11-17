"""Opt-in PostgreSQL coordination; never creates tables or falls back unlocked."""
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import math
import time

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from sqlalchemy.exc import SQLAlchemyError

from stock_check.stock_limits import LimitTimeout, LimitUnavailable, RequestPermit, INTERRUPTED_REQUEST_GUARD


def lock_key(namespace, identity):
    return int.from_bytes(hashlib.sha256((namespace + '\0' + identity).encode()).digest()[:8], 'big', signed=True)


@lru_cache(maxsize=1)
def engine():
    from db_url import build_main_db_url
    
    value = create_engine(build_main_db_url(), poolclass=NullPool,
                          connect_args={'connect_timeout': 10})
    if value.dialect.name != 'postgresql':
        raise LimitUnavailable('数据库统一限流需要 PostgreSQL')
    return value


@contextmanager
def exclusive(key, timeout=0):
    started = time.monotonic()
    try:
        with engine().connect() as conn:
            acquired = False
            try:
                while True:
                    acquired = bool(conn.execute(text('SELECT pg_try_advisory_lock(:key)'), {'key': key}).scalar())
                    conn.commit()
                    if acquired:
                        break
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise LimitTimeout('共享任务或接口正在执行')
                    time.sleep(min(.1, remaining))
                yield conn
            finally:
                
                if acquired:
                    conn.rollback()
                    conn.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': key})
                    conn.commit()
    except SQLAlchemyError:
        raise LimitUnavailable('共享限流数据库不可用，请检查连接及迁移；未放行请求') from None


@contextmanager
def request(app_id, endpoint, *, interval=1., timeout=600.):
    if any(not math.isfinite(value) or value < 0 for value in (interval, timeout)):
        raise ValueError('限流间隔及超时须为非负有限秒数')
    started = time.monotonic()
    key = lock_key('lingxing-request-v1', str(app_id) + '\0' + endpoint)
    with exclusive(key, timeout) as conn:
        conn.execute(text('INSERT INTO lingxing_request_limits (id, next_at) VALUES (:key, clock_timestamp()) ON CONFLICT (id) DO NOTHING'), {'key': key})
        delay = float(conn.execute(text('SELECT GREATEST(0, EXTRACT(EPOCH FROM next_at-clock_timestamp())) FROM lingxing_request_limits WHERE id=:key'), {'key': key}).scalar())
        conn.commit()
        if delay > timeout - (time.monotonic() - started):
            raise LimitTimeout('共享接口冷却超过本次等待预算')
        if delay:
            time.sleep(delay)
        if time.monotonic() - started > timeout:
            raise LimitTimeout('共享接口排队超时')

        def stamp(seconds):
            conn.execute(text("UPDATE lingxing_request_limits SET next_at=clock_timestamp()+(:seconds * interval '1 second') WHERE id=:key"), {'key': key, 'seconds': seconds})
            conn.commit()

        
        stamp(max(interval, INTERRUPTED_REQUEST_GUARD))
        permit = RequestPermit(waited=time.monotonic() - started)
        try:
            yield permit
        finally:
            stamp(max(interval, permit.cooldown))
