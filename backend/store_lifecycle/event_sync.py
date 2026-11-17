"""Bounded source ingestion. The caller commits; reads never write to external services."""
import hashlib
import json
import time
from datetime import date

from sqlalchemy.exc import SQLAlchemyError
from .models import StoreProfile, LifecycleEvent, uid, utcnow
from .event_models import EventSyncState, EventSourceRecord
from . import event_sources

DOMAINS = ('listing', 'listing_submissions', 'warehouse', 'logistics', 'amazon_receiving', 'inventory', 'ads', 'ads_amazon', 'ads_erp')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _leaf(db, event_id):
    row = db.get(LifecycleEvent, event_id)
    seen = set()
    for _ in range(100):
        if row.id in seen:
            raise ValueError('CORRECTION_CHAIN_INVALID')
        seen.add(row.id)
        child = db.query(LifecycleEvent).filter_by(corrects_id=row.id, evidence_status='VERIFIED').first()
        if child is None:
            return row
        row = child
    raise ValueError('CORRECTION_CHAIN_LIMIT')


def _human_reviewed(db, row):
    for _ in range(100):
        if row is None:
            return False
        if row.source == 'manual' and row.evidence_status == 'VERIFIED':
            return True
        row = db.get(LifecycleEvent, row.corrects_id) if row.corrects_id else None
    raise ValueError('CORRECTION_CHAIN_LIMIT')


def ingest(db, profile, domain, candidate, *, baseline, now):
    source_key = digest([str(profile.sid), profile.marketplace_id, candidate['key']])
    
    fact = {key: value for key, value in candidate.items() if key not in ('key', 'observed_at')}
    fingerprint = digest(fact)
    record = db.query(EventSourceRecord).filter_by(profile_id=profile.id, source=domain, source_key=source_key).first()
    if record and record.fingerprint == fingerprint:
        record.last_seen_at = now
        return 'unchanged'
    previous = _leaf(db, record.current_event_id) if record else None
    historical = record.baseline if record else baseline
    state = candidate.get('evidence_status', 'PENDING')
    
    if historical or _human_reviewed(db, previous):
        state = 'PENDING'
    revision = record.revision + 1 if record else 1
    event = LifecycleEvent(id=uid(), profile_id=profile.id, object_type='profile', object_id=profile.id,
        type=candidate['type'], source=domain, source_event_id=f'{source_key}:{revision}',
        evidence_status=state, occurred_at=candidate.get('occurred_at'), occurred_date=candidate.get('occurred_date'),
        date_precision=candidate.get('date_precision', 'UNKNOWN'), source_timezone=candidate.get('source_timezone'),
        observed_at=candidate.get('observed_at'), recorded_at=now, actor_user_id=None,
        corrects_id=previous.id if previous else None, quantity=candidate.get('quantity'), unit=candidate.get('unit'),
        payload={**candidate.get('payload', {}), 'recorded_by_system': True, 'baseline': historical,
                 'source_key': source_key, 'source_revision': revision, 'synced_at': now.isoformat()}, evidence=[])
    db.add(event)
    db.flush()
    if record:
        record.fingerprint, record.revision, record.current_event_id, record.last_seen_at = fingerprint, revision, event.id, now
    else:
        db.add(EventSourceRecord(profile_id=profile.id, source=domain, source_key=source_key, fingerprint=fingerprint,
                                revision=revision, current_event_id=event.id, baseline=historical, last_seen_at=now))
    profile.version += 1
    return 'changed' if record else 'created'


def sync_events(db, profile, source_connection, first, last, domains=DOMAINS, *, page_size=200, max_pages=2, force_baseline=False):
    if not isinstance(first, date) or not isinstance(last, date) or first > last or (last-first).days >= 90:
        raise ValueError('EVENT_RANGE_INVALID')
    if not 1 <= page_size <= 200 or not 1 <= max_pages <= 5 or set(domains) - set(DOMAINS):
        raise ValueError('EVENT_PAGE_INVALID')
    
    profile = db.query(StoreProfile).filter_by(id=profile.id).with_for_update().populate_existing().one()
    outcomes, deadline = {}, time.monotonic() + 35
    for domain in domains:
        if time.monotonic() >= deadline:
            outcomes[domain] = {'status': 'PARTIAL', 'remaining': True, 'error_code': 'TIME_BUDGET'}
            continue
        state = db.query(EventSyncState).filter_by(profile_id=profile.id, domain=domain).first()
        if state is None:
            state = EventSyncState(profile_id=profile.id, domain=domain, first=first, last=last, cursor={}, baseline_complete=False)
            db.add(state)
            db.flush()
        if state.first != first or state.last != last or state.status == 'SUCCEEDED':
            state.first, state.last, state.cursor = first, last, {}
        counts = {'seen': 0, 'created': 0, 'changed': 0, 'unchanged': 0}
        failed = False
        for _ in range(max_pages):
            try:
                page = event_sources.read_page(source_connection, profile, domain, first, last, state.cursor, page_size)
            except (SQLAlchemyError, ValueError) as exc:
                
                
                code = str(exc) if isinstance(exc, ValueError) and str(exc).isupper() and len(str(exc)) < 80 else 'SOURCE_UNAVAILABLE'
                disabled = code in {'ADS_HISTORY_NOT_CONFIGURED', 'WAREHOUSE_ACCESS_PATH_UNVERIFIED'}
                state.status, state.error_code, state.updated_at = ('NOT_CONFIGURED' if disabled else 'ERROR'), code, utcnow()
                outcomes[domain] = {**counts, 'status': state.status, 'remaining': not disabled, 'error_code': code,
                                    'coverage_status': 'UNKNOWN', 'checkpoint_id': state.id}
                failed = True
                break
            for candidate in page['items']:
                result = ingest(db, profile, domain, candidate, baseline=force_baseline or not state.baseline_complete, now=utcnow())
                counts['seen'] += 1
                counts[result] += 1
            state.cursor = page['cursor']
            state.status = 'PARTIAL' if page['remaining'] else 'SUCCEEDED'
            state.error_code = None
            state.last_success_at, state.updated_at = utcnow(), utcnow()
            if not page['remaining']:
                state.baseline_complete = True
                break
            if time.monotonic() >= deadline:
                break
        if not failed:
            outcomes[domain] = {**counts, 'status': state.status, 'remaining': state.status == 'PARTIAL',
                                'checkpoint_id': state.id, 'coverage_status': 'OBSERVED', 'baseline_complete': state.baseline_complete}
        db.flush()
    return {'profile_id': profile.id, 'from': first.isoformat(), 'to': last.isoformat(), 'domains': outcomes,
            'remaining': any(value.get('remaining') for value in outcomes.values())}
