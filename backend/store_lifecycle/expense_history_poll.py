"""Small, leased history updates behind the existing approval polling switch.

POLL_CURSOR runs are runtime progress, never complete-history coverage. HTTP runs
after releasing Portal connections. Native forms and derived rows commit together
only while the same unexpired claim is still owned. No scheduler is started here.
"""
from datetime import datetime, timedelta, timezone
import re
from time import monotonic
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import BigInteger, case, cast, func, inspect, select, text

from approval.payment_statistics_import import APPROVAL_CODE as OLD_CODE, prepare_archive as prepare_old, raw_digest
from approval.payment_statistics_models import PaymentImportRun, PaymentInstance, PaymentLine
from auth.models import Department
from .expense_history_collect import FeishuHistoryReader
from .expense_history_import import FLOW_NAMES, prepare_archive, store_instance
from .expenses import settings

FLOW_CODES = (OLD_CODE, *FLOW_NAMES)
CURSOR_STATUS = 'POLL_CURSOR'
LEASE_SECONDS = 90
PAGE_SIZE = 50
DISCOVERY_SECONDS = 300
ACTIVE_REFRESH_SECONDS = 900
COLD_REFRESH_DAYS = 7
COOLDOWN_SECONDS = 60
IMPORT_LOCK = 1297566539
MAX_FAILED_INSTANCES = 1000
MAX_INSTANCE_COOLDOWN_SECONDS = 3600


def _now():
    return datetime.now(timezone.utc)


def _ms(value):
    return int(value.timestamp() * 1000)


def _serialize(db):
    
    return db.bind.dialect.name != 'postgresql' or bool(db.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': IMPORT_LOCK}))


def _cursor_id(code):
    return str(uuid5(NAMESPACE_URL, 'portal-store-expense-history:' + code))


def _complete_window(state, tick):
    state['last_cutoff_ms'] = state.pop('window_end')
    state['last_discovered_ms'] = _ms(tick)
    for key in ('window_start', 'pending', 'page_token', 'seen_tokens', 'listing_done'):
        state.pop(key, None)


def _refresh_candidate(db, code, tick, failures=None):
    failures = failures or {}
    blocked = [key for key, value in failures.items() if value['retry_at_ms'] > _ms(tick)]
    active = func.coalesce(PaymentInstance.status.in_(('PENDING', 'UNKNOWN')) |
                          (PaymentInstance.source_end_ms >= _ms(tick - timedelta(days=7))), False)
    failure_order = ()
    if failures:
        failure_order = (
            case((PaymentInstance.instance_code.in_(list(failures)), 1), else_=0),
            case({key: value['last_attempt_ms'] for key, value in failures.items()},
                 value=PaymentInstance.instance_code, else_=0),
        )
    return db.scalar(select(PaymentInstance.instance_code).where(
        PaymentInstance.approval_code == code,
        PaymentInstance.instance_code.not_in(blocked),
        PaymentInstance.instance_code.in_(list(failures)) if len(failures) >= MAX_FAILED_INSTANCES else True,
        (active & (PaymentInstance.fetched_at <= tick - timedelta(seconds=ACTIVE_REFRESH_SECONDS))) |
        (~active & (PaymentInstance.fetched_at <= tick - timedelta(days=COLD_REFRESH_DAYS))),
    ).order_by(*failure_order, case((active, 0), else_=1), PaymentInstance.fetched_at,
               PaymentInstance.instance_code).limit(1))


def _ordered_flows(session_factory, codes):
    """Oldest actual claim first; short budgets cannot permanently prefer old payments."""
    with session_factory() as db:
        if not inspect(db.connection()).has_table(PaymentImportRun.__tablename__):
            return codes
        stamps = dict(db.execute(select(PaymentImportRun.approval_code,
            cast(PaymentImportRun.manifest['last_attempt_ms'].as_string(), BigInteger)).where(
                PaymentImportRun.id.in_([_cursor_id(code) for code in codes]))).all())
    return sorted(codes, key=lambda code: stamps.get(code) or 0)


def _claim(session_factory, code, tick):
    with session_factory() as db, db.begin():
        if not {'feishu_payment_instances', 'feishu_payment_lines', 'feishu_payment_import_runs'} <= set(inspect(db.connection()).get_table_names()):
            return None
        if not _serialize(db):
            return None
        row = db.scalar(select(PaymentImportRun).where(PaymentImportRun.id == _cursor_id(code)).with_for_update())
        if row is None:
            cutoff = db.scalar(select(func.max(PaymentImportRun.cutoff_ms)).where(
                PaymentImportRun.approval_code == code, PaymentImportRun.requested_from_ms == 1,
                PaymentImportRun.status.in_(('COMPLETE', 'COMPLETE_WITH_NEWER'))))
            if cutoff is None:
                return None  
            row = PaymentImportRun(id=_cursor_id(code), approval_code=code, requested_from_ms=1,
                cutoff_ms=cutoff, status=CURSOR_STATUS, manifest={'last_cutoff_ms': cutoff},
                listed_count=0, fetched_count=0, eligible_row_count=0, excluded_row_count=0, error_count=0)
            db.add(row)
        if row.status != CURSOR_STATUS or row.approval_code != code:
            return None
        state = dict(row.manifest or {})
        if max(state.get('lease_until_ms', 0), state.get('cooldown_until_ms', 0)) > _ms(tick):
            return None
        pending = state.get('pending') or []
        failures = state.get('instance_failures') or {}
        refresh = _refresh_candidate(db, code, tick, failures)
        retries = sorted(((key, value) for key, value in failures.items()
            if value['kind'] == 'new_detail' and value['retry_at_ms'] <= _ms(tick)),
            key=lambda item: (item[1]['last_attempt_ms'], item[0]))
        retry = ({'kind': 'retry_detail', 'instance_code': retries[0][0],
                  'window_start': retries[0][1]['window_start'], 'window_end': retries[0][1]['window_end']}
                 if retries else None)
        backlog_full = len(failures) >= MAX_FAILED_INSTANCES
        
        
        if refresh and state.get('last_action') in ('list', 'new_detail', 'retry_detail'):
            action = {'kind': 'refresh', 'instance_code': refresh}
        elif pending and not backlog_full:
            action = {'kind': 'new_detail', 'instance_code': pending[0],
                      'window_start': state['window_start'], 'window_end': state['window_end']}
        elif retry and (state.get('last_action') != 'retry_detail' or backlog_full):
            action = retry
        elif 'window_end' in state and not backlog_full:
            action = {'kind': 'list'}
        elif not backlog_full and _ms(tick) - state.get('last_discovered_ms', 0) >= DISCOVERY_SECONDS * 1000:
            first = max(1, state['last_cutoff_ms'] - 86400000)
            state.update(window_start=first, window_end=min(_ms(tick), first + 31 * 86400000),
                pending=[], page_token=None, seen_tokens=[], listing_done=False)
            action = {'kind': 'list'}
        else:
            if not refresh and not retry:
                return None
            action = {'kind': 'refresh', 'instance_code': refresh} if refresh else retry
        groups = set(db.scalars(select(PaymentLine.group_name).where(PaymentLine.group_name.is_not(None)).distinct()))
        if inspect(db.connection()).has_table(Department.__tablename__):
            groups.update(db.scalars(select(Department.name)))
        claim = str(uuid4())
        state.update(claim=claim, lease_until_ms=_ms(tick + timedelta(seconds=LEASE_SECONDS)), last_attempt_ms=_ms(tick))
        row.manifest = state
        db.flush()
        return {'cursor_id': row.id, 'approval_code': code, 'claim': claim, 'action': action,
                'state': dict(state), 'groups': sorted(g for g in groups if isinstance(g, str))}


def _read(reader, claim):
    action, state, code = claim['action'], claim['state'], claim['approval_code']
    if action['kind'] == 'list':
        params = {'approval_code': code, 'start_time': state['window_start'], 'end_time': state['window_end'], 'page_size': PAGE_SIZE}
        if state.get('page_token'):
            params['page_token'] = state['page_token']
        data = reader('/approval/v4/instances', params)
        codes, more = data.get('instance_code_list'), data.get('has_more')
        if (not isinstance(codes, list) or not isinstance(more, bool) or len(codes) > PAGE_SIZE
                or len(set(codes)) != len(codes)
                or any(not isinstance(c, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', c) for c in codes)):
            raise ValueError('invalid_history_page')
        next_token = data.get('page_token') if more else None
        if more and (not isinstance(next_token, str) or not next_token or len(state.get('seen_tokens', [])) >= 1000
                     or next_token in state.get('seen_tokens', [])):
            raise ValueError('invalid_history_cursor')
        return {'codes': codes, 'more': more, 'next_token': next_token}
    instance = action['instance_code']
    data = reader('/approval/v4/instances/' + instance, {'locale': 'zh-CN'})
    fetched = _now()
    if data.get('instance_code') != instance or data.get('approval_code') != code:
        raise ValueError('history_instance_identity_mismatch')
    if action['kind'] in ('new_detail', 'retry_detail') and not action['window_start'] <= int(data.get('start_time', 0)) <= action['window_end']:
        raise ValueError('history_instance_range_mismatch')
    manifest = {'approval_code': code, 'requested_from_ms': 1, 'cutoff_ms': _ms(fetched),
        'pages': [{'count': 1, 'has_more': False}], 'listing_complete': True,
        'listed_count': 1, 'fetched_count': 1, 'error_count': 0}
    record = {'code': instance, 'raw_data': data, 'sha256': raw_digest(data), 'fetched_at': fetched}
    parser = prepare_old if code == OLD_CODE else prepare_archive
    return {'item': parser(manifest, [record], claim['groups'])[0]}


def _finish(session_factory, claim, result=None, *, failed=False):
    tick = _now()
    with session_factory() as db, db.begin():
        if not _serialize(db):
            return False
        row = db.scalar(select(PaymentImportRun).where(PaymentImportRun.id == claim['cursor_id']).with_for_update())
        state = dict(row.manifest or {}) if row else {}
        if (row is None or row.status != CURSOR_STATUS or state.get('claim') != claim['claim']
                or state.get('lease_until_ms', 0) <= _ms(tick)):
            return False
        state.update(claim=None, lease_until_ms=0, last_action=claim['action']['kind'])
        action = claim['action']
        failures = dict(state.get('instance_failures') or {})
        if failed:
            state.update(error_code='FEISHU_HISTORY_READ_FAILED', cooldown_until_ms=_ms(tick + timedelta(seconds=COOLDOWN_SECONDS)))
            row.error_count += 1
            if action['kind'] != 'list':
                code = action['instance_code']
                count = min(int(failures.get(code, {}).get('attempts', 0)) + 1, 10)
                failure = {'kind': 'new_detail' if action['kind'] in ('new_detail', 'retry_detail') else 'refresh',
                    'attempts': count, 'last_attempt_ms': _ms(tick),
                    'retry_at_ms': _ms(tick + timedelta(seconds=min(MAX_INSTANCE_COOLDOWN_SECONDS, COOLDOWN_SECONDS * 2 ** (count - 1))))}
                if failure['kind'] == 'new_detail':
                    failure.update(window_start=action['window_start'], window_end=action['window_end'])
                failures[code] = failure
                if action['kind'] == 'new_detail':
                    if not state.get('pending') or state['pending'][0] != code:
                        raise ValueError('history_cursor_queue_mismatch')
                    state['pending'] = state['pending'][1:]
                    if not state['pending'] and state.get('listing_done'):
                        _complete_window(state, tick)
        else:
            state.update(error_code=None, cooldown_until_ms=0, last_success_ms=_ms(tick))
            action = claim['action']
            if action['kind'] == 'list':
                existing = dict(db.execute(select(PaymentInstance.instance_code, PaymentInstance.approval_code).where(
                    PaymentInstance.instance_code.in_(result['codes']))).all())
                if any(code != claim['approval_code'] for code in existing.values()):
                    raise ValueError('history_existing_flow_mismatch')
                
                
                state['pending'] = [code for code in result['codes'] if code not in existing and code not in failures]
                state['listing_done'] = not result['more']
                state['page_token'] = result['next_token']
                if result['next_token']:
                    state['seen_tokens'] = [*state.get('seen_tokens', []), result['next_token']]
                row.listed_count += len(result['codes'])
                if not state['pending'] and state['listing_done']:
                    _complete_window(state, tick)
            else:
                store_instance(db, result['item'], row.id)
                failures.pop(action['instance_code'], None)
                row.fetched_count += 1
                if action['kind'] == 'new_detail':
                    if not state.get('pending') or state['pending'][0] != action['instance_code']:
                        raise ValueError('history_cursor_queue_mismatch')
                    state['pending'] = state['pending'][1:]
                    if not state['pending'] and state.get('listing_done'):
                        _complete_window(state, tick)
            row.finished_at = tick
        state['instance_failures'] = failures
        row.manifest = state
        row.cutoff_ms = state['last_cutoff_ms']
        db.flush()
        return True


def poll_expense_history(session_factory, *, reader_factory=FeishuHistoryReader,
                         max_actions=3, budget_seconds=30, flow_codes=FLOW_CODES):
    """Call from jobs.poll_approvals; do not call from GET/Web startup.

    At most one action per flow per invocation. Completed baseline is required;
    three flows never share a data/statistics scope. Failures keep old rows.
    """
    if not settings().get('approval_poll_enabled'):
        return {'enabled': False, 'read': 0, 'failed': 0, 'skipped': 0}
    if not 1 <= max_actions <= 3 or not 1 <= budget_seconds <= 45 or any(code not in FLOW_CODES for code in flow_codes):
        raise ValueError('invalid_history_poll_budget')
    counts = {'enabled': True, 'read': 0, 'failed': 0, 'skipped': 0}
    start, actions, reader = monotonic(), 0, None
    for code in _ordered_flows(session_factory, tuple(dict.fromkeys(flow_codes))):
        if actions >= max_actions or monotonic() - start >= budget_seconds:
            break
        claim = _claim(session_factory, code, _now())
        if not claim:
            counts['skipped'] += 1
            continue
        actions += 1
        try:
            if reader is None:
                reader = reader_factory()
            result = _read(reader, claim)
            adopted = _finish(session_factory, claim, result)
            counts['read' if adopted else 'skipped'] += 1
        except Exception:
            
            _finish(session_factory, claim, failed=True)
            counts['failed'] += 1
            if reader is None:
                break
    return counts
