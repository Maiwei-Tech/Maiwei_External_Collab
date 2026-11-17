"""Service credentials and counters; no raw keys/phones in persistent audit data."""
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import re
import secrets
import uuid

from fastapi import HTTPException
from sqlalchemy import update

from . import service
from .models import LogisticsAdminEvent, LogisticsCall, LogisticsClient


@dataclass(frozen=True)
class Principal:
    id: str
    name: str
    key_hash: str = field(repr=False)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def credential(client_id):
    key = 'lq_' + client_id + '.' + secrets.token_urlsafe(32)
    return key, hashlib.sha256(key.encode()).hexdigest()


def authenticate(db, key):
    if not isinstance(key, str) or not re.fullmatch(r'lq_[a-f0-9-]{36}\.[A-Za-z0-9_-]{43}', key):
        raise HTTPException(401, '需要有效的 X-Logistics-Service-Key')
    cid = key[3:39]
    row = db.get(LogisticsClient, cid, populate_existing=True)
    hashed = hashlib.sha256(key.encode()).hexdigest()
    if row is None or not row.enabled or not hmac.compare_digest(row.key_hash, hashed):
        raise HTTPException(401, '物流服务凭据无效或已停用')
    return Principal(row.id, row.name, hashed)


def locked_client(db, client_id):
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(update(LogisticsClient).where(LogisticsClient.id == client_id).values(id=client_id))
    row = db.query(LogisticsClient).filter_by(id=client_id).with_for_update().one_or_none()
    if row is None:
        raise HTTPException(404, '物流调用方不存在')
    db.refresh(row)
    return row


def check_key(row, key_hash):
    if not row.enabled or not hmac.compare_digest(row.key_hash, key_hash or ''):
        raise HTTPException(401, '物流服务凭据无效或已停用')


def client_view(row):
    data = {name: getattr(row, name) for name in (
        'id', 'name', 'enabled', 'daily_limit', 'quota_day', 'issued', 'minute_limit', 'created_by')}
    data.update(created_at=row.created_at.isoformat(sep=' '), updated_at=row.updated_at.isoformat(sep=' '))
    
    data['version'] = fingerprint([row.id, row.name, row.enabled, row.daily_limit,
                                   row.minute_limit, row.key_hash, data['updated_at']])
    return data


def event(db, actor, action, *, client_id=None, cache_key=None, payload=None):
    db.add(LogisticsAdminEvent(id=str(uuid.uuid4()), actor_id=actor, action=action,
        client_id=client_id, cache_key=cache_key, payload=payload or {}, recorded_at=service.now(db)))


def create_client(db, payload, actor):
    at, cid = service.now(db), str(uuid.uuid4())
    key, hashed = credential(cid)
    row = LogisticsClient(id=cid, name=payload.name, key_hash=hashed, enabled=True,
        daily_limit=payload.daily_limit, quota_day='', issued=0, minute_limit=payload.minute_limit,
        minute_count=0, created_by=actor, created_at=at, updated_at=at)
    db.add(row)
    event(db, actor, 'client_created', client_id=cid, payload={
        'name': row.name, 'daily_limit': row.daily_limit, 'minute_limit': row.minute_limit})
    db.commit()
    return {**client_view(row), 'service_key': key}


def update_client(db, client_id, payload, actor):
    row = locked_client(db, client_id)
    before = client_view(row)
    if not hmac.compare_digest(before['version'], payload.version):
        raise HTTPException(409, '调用方配置已变化，请重新读取后修改')
    for name in ('name', 'enabled', 'daily_limit', 'minute_limit'):
        setattr(row, name, getattr(payload, name))
    row.updated_at = service.now(db)
    event(db, actor, 'client_updated', client_id=client_id, payload={'before': before, 'after': client_view(row)})
    db.commit()
    return client_view(row)


def rotate_key(db, client_id, version, actor):
    row = locked_client(db, client_id)
    if not hmac.compare_digest(client_view(row)['version'], version):
        raise HTTPException(409, '调用方配置已变化，请重新读取后轮换')
    key, row.key_hash = credential(client_id)
    row.updated_at = service.now(db)
    event(db, actor, 'key_rotated', client_id=client_id)
    db.commit()
    return {**client_view(row), 'service_key': key}


def begin_call(db, principal, carrier, tracking):
    row = locked_client(db, principal.id)
    check_key(row, principal.key_hash)
    at = service.now(db)
    minute = at.replace(second=0, microsecond=0)
    if row.minute_start != minute:
        row.minute_start, row.minute_count = minute, 0
    if row.minute_count >= row.minute_limit:
        db.rollback()
        raise HTTPException(429, '该调用方本分钟请求已达上限', headers={'Retry-After': '60'})
    row.minute_count += 1
    cid = str(uuid.uuid4())
    db.add(LogisticsCall(id=cid, client_id=principal.id, cache_key=service.identity(carrier, tracking)[0],
        carrier=carrier, tracking=tracking, status='running', provider_calls=0, started_at=at))
    db.commit()
    return cid


def charge_client(db, client_id, key_hash, at, call_id):
    """Called under the global guard; global -> client is the fixed lock order."""
    row = locked_client(db, client_id)
    check_key(row, key_hash)
    if row.quota_day != at.date().isoformat():
        row.quota_day, row.issued = at.date().isoformat(), 0
    if row.issued >= row.daily_limit:
        raise HTTPException(429, '该调用方今日外部物流查询已达上限')
    call = db.get(LogisticsCall, call_id)
    if call is None or call.client_id != client_id or call.finished_at is not None:
        raise HTTPException(409, '本次物流调用记录无效')
    active = db.query(LogisticsCall).filter(LogisticsCall.finished_at.is_(None),
        LogisticsCall.started_at > at - service.LEASE_TTL, LogisticsCall.provider_calls > 0).count()
    if active >= 4:
        raise HTTPException(429, '外部物流查询正在处理其他请求，请稍后重试', headers={'Retry-After': '2'})
    row.issued += 1
    call.provider_calls += 1


def finish_call(db, call_id, result=None, http_status=200):
    row = db.get(LogisticsCall, call_id, populate_existing=True)
    result = result or {}
    row.status = result.get('status', 'rejected' if http_status < 500 else 'unavailable')
    row.source = result.get('source')
    row.error_kind = result.get('error_kind') or ('request_rejected' if http_status >= 400 else None)
    row.queried_at = result.get('queried_at')
    row.http_status, row.finished_at = http_status, service.now(db)
    db.commit()
