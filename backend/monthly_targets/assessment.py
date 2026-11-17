"""Selected-month assessment context, using existing BI policy and read-only snapshots."""
from collections import defaultdict

from sqlalchemy import text
from sqlalchemy.orm import Session

from monthly_targets.domain import month_start


def pending_assessment(month, reason):
    return dict(month=None, status='pending', reason=reason, minimum=None,
                cultivate=None, head=None, first_available=None, hire_date=None,
                calc_start=None, as_of=month_start(month).isoformat(), shops=[])


def assessment_for_scope(scope, month, first_available, hire_date=None):
    from mwkj2_api import inventory_router as bi

    as_of = month_start(month)
    result = pending_assessment(month, '')
    hire_date = bi._as_date(hire_date)
    result['hire_date'] = hire_date.isoformat() if hire_date else None
    shops = [dict(sid=str(shop['sid']), shop_name=shop.get('name') or '',
                  site=scope['site'], first_available=first_available.get(str(shop['sid'])))
             for shop in scope['shops']]
    
    pack = bi._operator_target_pack(scope['name'], shops, as_of, hire_date)
    raw_dates = [bi._as_date(shop['first_available']) for shop in shops]
    if raw_dates and all(raw_dates):
        result['first_available'] = min(raw_dates).isoformat()
    adjusted = {shop['sid']: shop for shop in pack.get('shops', [])}
    result['shops'] = [dict(sid=shop['sid'], name=shop['shop_name'],
                           first_available=bi._as_date(shop['first_available']).isoformat()
                           if bi._as_date(shop['first_available']) else None,
                           adjusted_first_available=adjusted.get(shop['sid'], {}).get('first_available'),
                           assess_month=adjusted.get(shop['sid'], {}).get('assess_month'))
                       for shop in shops]
    if len(adjusted) == len(shops) and adjusted:
        first = min(bi._as_date(shop['first_available']) for shop in adjusted.values())
        sell_start = max(first, hire_date) if hire_date else first
        start = bi._add_months(bi._next_month_first(sell_start),
                               bi.OPERATOR_MONTH_AGE_ADJUST.get(scope['name'], 0))
        result['calc_start'] = start.isoformat()
    if pack['status'] != 'ready':
        result['reason'] = pack.get('reason') or '考核月待核'
        if result['reason'] == '尚未进入 M1':
            result['status'] = 'not_started'
        return result
    age = pack['shops'][0]['assess_month']
    result.update(month=age, status='ready', minimum=pack['minimum'],
                  cultivate=pack['cultivate'], head=pack['head'])
    if scope['name'] in bi.OPERATOR_SCORECARD_MONTH_OVERRIDES:
        result['reason'] = '考核月沿用BI已确认的人工月龄修正'
    return result


def load_assessments(db, conn, scopes, month, names_by_user):
    """Read only authorized SID snapshots; missing facts never trigger FBA history scans."""
    from mwkj2_api import inventory_router as bi

    if not scopes:
        return {}
    sids = sorted({str(shop['sid']) for scope in scopes for shop in scope['shops']})
    
    
    with Session(db.get_bind()) as lookup:
        first_available, _ = bi._first_available_snapshot_rows(lookup, sids)
    names = sorted({name for scope in scopes
                    for name in [scope['name'], *names_by_user.get(scope['user_id'], [])]})
    params = {f'assessment_name{i}': name for i, name in enumerate(names)}
    placeholders = ','.join(f':{key}' for key in params)
    identity = conn.execute(text(f"""
        SELECT TRIM(SUBSTRING_INDEX(`姓名`, '|', 1)) AS operator, `入职日期` AS hire_date
        FROM user_ids WHERE `入职日期` IS NOT NULL
          AND TRIM(SUBSTRING_INDEX(`姓名`, '|', 1)) IN ({placeholders})
    """), params).mappings().all()
    hired = defaultdict(set)
    for row in identity:
        hire = bi._as_date(row['hire_date'])
        if hire:
            hired[str(row['operator']).strip()].add(hire)
    result = {}
    for scope in scopes:
        aliases = {scope['name'], *names_by_user.get(scope['user_id'], [])}
        dates = {hire for name in aliases for hire in hired.get(name, set())}
        key = (scope['user_id'], scope['site'])
        if len(dates) > 1:
            result[key] = pending_assessment(month, '入职日期记录冲突，考核月待核')
        else:
            result[key] = assessment_for_scope(scope, month, first_available,
                                               next(iter(dates)) if dates else None)
    return result
