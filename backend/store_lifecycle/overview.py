"""Overview counts use the authorized filtered scope, never just the current page.

Project only the fields needed for counts; do not load inventory, expense payloads
or call external sources while opening the overview.
"""
from datetime import datetime, timedelta, timezone
from sqlalchemy import and_, or_

from . import service
from .models import BenefitProfile, BenefitRecord, NurtureDay, StoreProfile
from .operating import timestamp
from .operating_models import OperatingSnapshot


def data_needs_review(metrics, now):
    for index, metric in enumerate(metrics):
        if not isinstance(metric, dict) or metric.get('quality') != 'OK' or metric.get('value') in (None, ''):
            return True
        synced = timestamp(metric.get('synced_at'))
        if not synced or now - synced > timedelta(hours=24):
            return True
        
        if index == 2:
            status = str(metric.get('value', '')).strip().upper()
            if status in {'AUTH_ERROR', 'UNAUTHORIZED', 'EXPIRED', '授权失效', '授权过期', '未授权'} or status.startswith('授权异常'):
                return True
    return False


def review_flags(db, query, *, monitored=True):
    now = datetime.now(timezone.utc)
    today = service.business_today()
    fields = [StoreProfile.id, StoreProfile.stage, StoreProfile.amazon_status,
              StoreProfile.portal_store_id, StoreProfile.sid, StoreProfile.seller_id,
              StoreProfile.marketplace_id, StoreProfile.stop_items, StoreProfile.new_shop_confirmed,
              StoreProfile.nurture_start, StoreProfile.first_shipment_date, StoreProfile.nurture_paused_at,
              NurtureDay.status.label('day_status')]
    metrics = [OperatingSnapshot.metrics[key] for key in ('listing_count', 'fba_available', 'erp_authorization')]
    rows = query.with_entities(*fields, *metrics).outerjoin(
        OperatingSnapshot, OperatingSnapshot.profile_id == StoreProfile.id).outerjoin(
        NurtureDay, and_(NurtureDay.profile_id == StoreProfile.id, NurtureDay.date == today)).yield_per(200)
    result = {}
    for row in rows:
        todos = service.profile_todos(row) if monitored else []
        needs_nurture = (row.new_shop_confirmed and row.nurture_start and row.nurture_start <= today
                         and (not row.first_shipment_date or row.first_shipment_date > today)
                         and (not row.nurture_paused_at or row.nurture_paused_at > today)
                         and row.day_status not in {'COMPLETED', 'EXEMPT', 'NOT_APPLICABLE'}
                         and service.rules()['enabled'])
        if not needs_nurture:
            todos = [todo for todo in todos if todo['type'] != 'NURTURE']
        data_review = monitored and data_needs_review(row[-3:], now)
        unbound = any(item['type'] == 'IDENTITY_UNVERIFIED' for item in todos)
        if data_review and not unbound:
            todos.append({'type': 'DATA_REVIEW'})
        result[row.id] = {'stage': row.stage, 'unbound': unbound, 'data_review': data_review,
                          'at_risk': row.amazon_status == 'AT_RISK', 'todos': todos}
    
    if not monitored or not result:
        return result
    for row in db.query(BenefitProfile.profile_id, BenefitRecord.id, BenefitRecord.name,
                        BenefitRecord.use_deadline).join(BenefitRecord).filter(
            BenefitProfile.profile_id.in_(result),
            BenefitRecord.qualification == 'APPLICABLE',
            or_(BenefitRecord.usage_status.is_(None), BenefitRecord.usage_status != 'EXHAUSTED'),
            BenefitRecord.use_deadline >= today, BenefitRecord.use_deadline <= today + timedelta(days=7)):
        result[row.profile_id]['todos'].append({'type': 'BENEFIT_EXPIRING', 'id': row.id,
                                               'name': row.name, 'due_date': row.use_deadline})
    return result


def actionable_count(todos):
    return sum(todo['type'] != 'DATA_REVIEW' for todo in todos)


def matches_issue(flags, issue):
    return {
        'UNBOUND': flags['unbound'],
        'AT_RISK': flags['at_risk'],
        'STOPPING': flags['stage'] in ('STOPPING', 'STOPPED'),
        'NEEDS_ATTENTION': actionable_count(flags['todos']) > 0,
        'DATA_REVIEW': flags['data_review'],
    }.get(issue, True)


def summarize(flags):
    rows = list(flags.values())
    return {'total': len(rows), 'nurturing': sum(row['stage'] == 'NURTURING' for row in rows),
            'stopped': sum(row['stage'] == 'STOPPED' for row in rows),
            'unbound': sum(row['unbound'] for row in rows),
            'needs_attention': sum(actionable_count(row['todos']) > 0 for row in rows),
            'data_review': sum(row['data_review'] for row in rows)}
