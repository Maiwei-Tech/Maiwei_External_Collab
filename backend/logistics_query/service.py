"""Database cache and fenced claims shared by all authorized logistics entry points.

The guard is held only for short DB work. Neither HTTP nor waiting holds a
transaction/connection. Callers must finish their business transaction first.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select, update

from restock_board.purchase_action_models import PurchaseActionGuard, PurchaseTraceCache
from restock_board.purchase_tracking import CST, ERROR_MESSAGES, trace_failure
from stock_check.core.stock_trace import carrier_code, company_key

TTL = timedelta(hours=2)
ERROR_TTL = timedelta(minutes=10)
LEASE_TTL = timedelta(minutes=2)  
WAIT_SECONDS = 20
PENDING_SIGN_ERRORS = {'sign_evidence_incomplete', 'sign_evidence_conflict', 'historical_unverified'}


def confirmed(result):
    return bool(isinstance(result, dict) and result.get('status') == 'signed'
                and result.get('sign_verified') is True)


def identity(carrier, tracking):
    carrier = carrier_code(carrier) or company_key(carrier)
    tracking = str(tracking or '').strip().upper()
    key = hashlib.sha256(json.dumps([carrier, tracking], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return key, carrier, tracking


def now(db):
    if db.get_bind().dialect.name == 'postgresql':
        return db.scalar(select(func.timezone('Asia/Shanghai', func.clock_timestamp())))
    return datetime.now(CST).replace(tzinfo=None)


def guard(db):
    if db.get_bind().dialect.name == 'sqlite':
        
        db.execute(update(PurchaseActionGuard).where(PurchaseActionGuard.id == 1).values(id=1))
    row = db.query(PurchaseActionGuard).filter_by(id=1).with_for_update().one_or_none()
    if row is None:
        raise HTTPException(503, '物流查询存储尚未初始化，请完成部署迁移')
    db.refresh(row)
    return row


def reusable(cache, at):
    if cache is None:
        return False
    if cache.status == 'signed':
        return confirmed(getattr(cache, 'result', None))
    if cache.status == 'running':
        end = getattr(cache, 'lease_until', None) or cache.queried_at + ERROR_TTL
    elif cache.status == 'unavailable':
        end = getattr(cache, 'retry_after', None) or cache.queried_at + ERROR_TTL
    else:
        end = getattr(cache, 'expires_at', None) or cache.queried_at + TTL
    return cache.queried_at <= at < end


def snapshot(outcome):
    """Only per-waybill evidence; never share an action's PO/user/phone/request payload."""
    if not isinstance(outcome, dict) or outcome.get('status') not in {'signed', 'not_confirmed', 'unavailable'}:
        return trace_failure('invalid_response')
    if outcome['status'] == 'signed' and not confirmed(outcome):
        return trace_failure('sign_evidence_incomplete')
    if outcome['status'] == 'unavailable':
        kind = outcome.get('error_kind')
        result = trace_failure(kind if kind in ERROR_MESSAGES else 'provider_error',
                               http_status=outcome.get('http_status'), provider_code=outcome.get('provider_code'))
    else:
        result = {'status': outcome['status'], 'signed_at': outcome.get('signed_at')}
    for name in ('history', 'signed_detail', 'detail', 'carrier', 'sign_verified'):
        if name in outcome:
            result[name] = deepcopy(outcome[name])
    return result


def cached_result(cache):
    unverified = cache.status == 'signed' and not confirmed(cache.result)
    if unverified:
        result = trace_failure('historical_unverified')
    elif cache.status in {'signed', 'not_confirmed'}:
        result = deepcopy(cache.result) if cache.result else {
            'status': cache.status, 'signed_at': cache.signed_at,
            'queried_at': cache.queried_at.isoformat(sep=' ')}
    elif cache.status == 'unavailable':
        saved = cache.last_error or {}
        result = snapshot({**saved, 'status': 'unavailable'})
        if saved.get('queried_at'):
            result['queried_at'] = saved['queried_at']
    else:
        result = {'status': 'running', 'signed_at': None}
    result.setdefault('queried_at', cache.queried_at.isoformat(sep=' '))
    result.update(source='cache', expires_at=cache.expires_at.isoformat(sep=' ') if cache.expires_at else None)
    if (unverified or cache.status in {'running', 'unavailable'}) and cache.result:
        result['last_success'] = deepcopy(cache.result)
    result['permanent'] = cache.status == 'signed' and confirmed(cache.result)
    if cache.retry_after and cache.status == 'unavailable':
        result['retry_after'] = cache.retry_after.isoformat(sep=' ')
    return result


def charge(db, limit, *, client_id=None, key_hash=None, call_id=None):
    """Count actual trace_search calls (including stock recognition fallbacks)."""
    try:
        row = guard(db)
        at = now(db)
        if row.quota_day != at.date().isoformat():
            row.quota_day, row.issued = at.date().isoformat(), 0
        if limit and row.issued >= limit:
            raise HTTPException(429, '今日物流请求已达上限，本批剩余运单未查询')
        if client_id is not None:
            from .clients import charge_client
            charge_client(db, client_id, key_hash, at, call_id)
        row.issued += 1
        db.commit()
    except BaseException:
        db.rollback()
        raise


def lookup(db, carrier, tracking, fetch, *, action_id=None, retry_phone=False, seed=None, wait_seconds=WAIT_SECONDS):
    """fetch executes once per claim; concurrent readers wait or see an explicit running result.

    seed checks legacy evidence before a missing/expired shared claim would call
    upstream. A signed row never calls fetch or refills missing history.
    """
    key, carrier, tracking = identity(carrier, tracking)
    deadline = time.monotonic() + wait_seconds
    lease = str(uuid.uuid4())
    while True:
        guard(db)
        at = now(db)
        cache = db.get(PurchaseTraceCache, key, populate_existing=True)
        correcting = (retry_phone and cache is not None and cache.status == 'unavailable'
                      and (cache.last_error or {}).get('error_kind') in {None, 'phone_verification'})
        if reusable(cache, at) and not correcting:
            result = cached_result(cache)
            waiting = cache.status == 'running' and time.monotonic() < deadline
            db.commit()
            if waiting:
                time.sleep(0.2)
                continue
            return result
        previous = seed() if seed else None
        missing = cache is None
        if missing:
            cache = PurchaseTraceCache(key=key, carrier=carrier, tracking=tracking,
                                       status='running', queried_at=at)
            db.add(cache)
        if previous:
            outcome, checked = previous
            if (checked <= at and (confirmed(outcome) or
                    (outcome.get('status') == 'not_confirmed' and missing and at < checked + TTL))):
                cache.status, cache.signed_at, cache.queried_at = outcome['status'], outcome.get('signed_at'), checked
                cache.result = {**snapshot(outcome), 'queried_at': checked.isoformat(sep=' ')}
                cache.expires_at = None if cache.status == 'signed' else checked + TTL
                cache.last_error = cache.retry_after = cache.lease_id = cache.lease_until = None
                cache.carrier, cache.tracking, cache.action_id = carrier, tracking, action_id
                result = cached_result(cache)
                db.commit()
                return result
        prior_status = cache.status
        cache.carrier, cache.tracking = carrier, tracking
        cache.status, cache.lease_id, cache.lease_until = 'running', lease, at + LEASE_TTL
        cache.action_id = action_id
        
        db.commit()
        break
    try:
        outcome = snapshot(fetch())
    except HTTPException:
        
        guard(db)
        cache = db.get(PurchaseTraceCache, key, populate_existing=True)
        if cache.lease_id == lease:
            if missing:
                db.delete(cache)
            else:
                cache.status = prior_status
                cache.lease_id = cache.lease_until = None
        db.commit()
        raise
    except Exception:
        outcome = trace_failure('internal')
    guard(db)
    cache = db.get(PurchaseTraceCache, key, populate_existing=True)
    at = now(db)
    if cache.lease_id != lease or cache.status == 'signed':
        
        result = cached_result(cache)
        db.commit()
        return result
    cache.status, cache.queried_at = outcome['status'], at
    cache.lease_id = cache.lease_until = None
    if outcome['status'] == 'unavailable':
        cache.last_error = {**outcome, 'queried_at': at.isoformat(sep=' ')}
        cache.retry_after = at + (TTL if outcome.get('error_kind') in PENDING_SIGN_ERRORS else ERROR_TTL)
        cache.signed_at = None
    else:
        cache.result = {**outcome, 'queried_at': at.isoformat(sep=' ')}
        cache.signed_at = outcome.get('signed_at')
        cache.expires_at = None if outcome['status'] == 'signed' else at + TTL
        cache.last_error = None
        cache.retry_after = None
    result = {**cached_result(cache), 'source': 'apispace'}
    db.commit()
    return result
