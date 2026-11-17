"""Small durable job journal, independent of the immutable release tree."""
from datetime import datetime
from fastapi import HTTPException
from fba_inbound.datadir import data_root, disk_ready
from purchase_negotiation.advice.storage import atomic, read
from .policy import KINDS, local_now, next_attempt, plan


def root():
    if not disk_ready():
        raise HTTPException(503, '文件数据盘未就绪，自动更新未开始')
    return data_root('data/purchase_supplier_refresh').resolve()


def path(kind):
    if kind not in KINDS:
        raise ValueError('unknown refresh kind')
    return root() / (kind + '.json')


def load(kind):
    return read(path(kind), {})


def save(kind, value):
    atomic(path(kind), value)


def status(kind):
    
    now = local_now()
    value = {**plan(kind, now), **load(kind)}
    if value.get('status') == 'error' and value.get('retry_after'):
        earliest = max(now, datetime.fromisoformat(value['retry_after']))
        value['retry_after'] = next_attempt(kind, earliest).isoformat()
    return value
