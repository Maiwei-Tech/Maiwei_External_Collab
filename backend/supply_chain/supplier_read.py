"""Serialize the supplier endpoint across Portal processes on the shared disk."""
import hashlib
import json
import math
import os
import time

from fba_inbound.datadir import data_root, disk_ready
from purchase_supplier_refresh.locking import Busy, FileLock

PATH = '/erp/sc/data/local_inventory/supplier'
MIN_GAP = 1.5  
RETRY_DELAYS = (5, 10, 20, 40)
WAIT_LIMIT = 180
UNKNOWN_COOLDOWN = 120  


def _path(app_id):
    if not disk_ready():
        raise OSError('数据盘未就绪，未查询供应商接口')
    identity = hashlib.sha256((app_id + ':' + PATH).encode()).hexdigest()
    return data_root('data/lingxing_read_limits') / (identity + '.lock')


def _lock(path, deadline):
    while True:
        try:
            return FileLock(path)
        except Busy:
            if time.monotonic() >= deadline:
                raise TimeoutError('供应商接口排队超时，未并发查询') from None
            time.sleep(.05)


def _state(handle):
    handle.seek(0)
    raw = handle.read(1025)
    if raw == b'0':
        return {'next_allowed_at': 0, 'calls': 0, 'throttled': 0}
    try:
        value = json.loads(raw)
        timestamp = value['next_allowed_at']
        if len(raw) > 1024 or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
            raise ValueError()
        if any(type(value.get(k)) is not int or value[k] < 0 for k in ('calls', 'throttled')):
            raise ValueError()
        return value
    except (ValueError, KeyError, TypeError):
        raise OSError('供应商接口限流状态不可读，未发起查询') from None


def _save(handle, value):
    handle.seek(0)
    handle.write(json.dumps(value, separators=(',', ':')).encode())
    handle.truncate()
    handle.flush()
    os.fsync(handle.fileno())


def request(client, body):
    """Only the read-only supplier URL is retried; unknown results cool down."""
    app_id, _ = client._creds()
    path = _path(app_id)
    deadline = time.monotonic() + WAIT_LIMIT
    for attempt in range(len(RETRY_DELAYS) + 1):
        with _lock(path, deadline) as lock:
            state = _state(lock.handle)
            while state['next_allowed_at'] > time.time():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('供应商接口冷却中，未提前重试')
                time.sleep(min(state['next_allowed_at'] - time.time(), remaining, 1))
            
            
            state.update(next_allowed_at=time.time() + UNKNOWN_COOLDOWN, calls=state['calls'] + 1)
            _save(lock.handle, state)
            result = client._request(PATH, body, _retry=True, timeout=30)
            limited = isinstance(result, dict) and str(result.get('code')) == '3001008'
            if limited:
                state['throttled'] += 1
            delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)] if limited else MIN_GAP
            state['next_allowed_at'] = time.time() + delay
            _save(lock.handle, state)
        if not limited:
            return result
    return result
