"""Confirmed shop downtime and a separately authorized reward decision."""
import calendar
import hashlib
import json
from datetime import date, timedelta

from sqlalchemy import func, text

from auth.models import User
from auth.utils import is_admin
from monthly_targets.models import TargetEvent, TargetSettings
from monthly_targets.performance import evidence_scopes, number, rules_view
from monthly_targets.performance_sync import guard, log_event
from monthly_targets.service import fail


def latest(db, month, action, people):
    ids = [person['user_id'] for person in people]
    if not ids:
        return {}
    uid = TargetEvent.payload['user_id'].as_integer()
    newest = db.query(func.max(TargetEvent.id)).filter(TargetEvent.month == month,
        TargetEvent.action == action, uid.in_(ids)).group_by(uid)
    rows = db.query(TargetEvent.id, TargetEvent.month, TargetEvent.actor_id, TargetEvent.payload,
        TargetEvent.created_at).filter(TargetEvent.id.in_(newest)).all()
    return {row.payload['user_id']: row for row in rows}


def policy(db, actor, rules):
    approver = db.query(User.id, User.full_name, User.is_active).filter(User.id == rules['suspension_approver_id']).one_or_none() if rules.get('suspension_approver_id') else None
    active = bool(approver and approver.is_active)
    can_decide = bool(active and actor.id == approver.id)
    candidates = []
    if is_admin(actor):
        settings = db.get(TargetSettings, 1)
        if settings and settings.reviewer_ids:
            candidates = [dict(id=uid, name=name) for uid, name in db.query(User.id, User.full_name).filter(
                User.id.in_(settings.reviewer_ids), User.is_active.is_(True)).all()]
    return dict(suspension_approver=dict(id=approver.id, name=approver.full_name, active=active) if approver else None,
        can_record_suspension=False, can_decide_suspension=can_decide,
        approver_candidates=candidates)


def context(db, actor, month, people, rules):
    return dict(suspensions=latest(db, month, 'performance_suspension', people),
        decisions=latest(db, month, 'performance_award_decision', people), policy=policy(db, actor, rules))


def daily_sales(conn, month, shops):
    sids = sorted({str(shop['sid']) for shop in shops})
    if not sids or len(sids) > 50:
        fail(422, '单次仅支持1至50家完整授权店铺')
    start = date.fromisoformat(month + '-01')
    count = calendar.monthrange(start.year, start.month)[1]
    params = dict(start=start.isoformat(), end=(start + timedelta(days=count)).isoformat())
    params.update({f'sid{i}': sid for i, sid in enumerate(sids)})
    placeholders = ','.join(f':sid{i}' for i in range(len(sids)))
    rows = conn.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(15000) */ sid, DATE(order_time) AS day,
        SUM(Sales) AS sales, COUNT(*) AS source_rows, COUNT(Sales) AS known_rows
        FROM sale_all WHERE sid IN (''' + placeholders + ''') AND order_time>=:start AND order_time<:end
        GROUP BY sid, DATE(order_time)'''), params).mappings().all()
    found = {(str(row['sid']), str(row['day'])[:10]): row for row in rows}
    result = {}
    for sid in sids:
        days = []
        for offset in range(count):
            day = (start + timedelta(days=offset)).isoformat()
            row = found.get((sid, day))
            sales = float(number(row['sales'])) if row and row['known_rows'] == row['source_rows'] else None
            days.append(dict(date=day, sales=sales, source_rows=int(row['source_rows']) if row else 0,
                state='missing' if not row else 'unknown' if sales is None else 'zero' if sales == 0 else 'available'))
        result[sid] = days
    return result


def adjust_turnovers(conn, month, people, turnovers, suspensions):
    for person in people:
        entry = suspensions.get(person['user_id'])
        if not entry:
            continue
        value = turnovers.get(person['user_id'])
        if not value:
            continue
        value.update(original_days=value['days'], original_avg_daily_sales=value['avg_daily_sales'],
            excluded_days=0, adjustment_state='pending')
        if entry.payload['scope_hash'] != person['scope_hash']:
            value['adjustment_state'] = 'scope_changed'
            continue
        records = daily_sales(conn, month, person['shops'])
        source_total = sum(number(day['sales']) for days in records.values() for day in days if day['sales'] is not None)
        if any(day['state'] == 'unknown' for days in records.values() for day in days) or source_total != number(value['total_sales']):
            value['adjustment_state'] = 'source_changed'
            continue
        average = number(0)
        for sid, days in records.items():
            excluded = set(entry.payload['entries'].get(sid, []))
            if len(excluded) >= len(days):
                value['adjustment_state'] = 'no_effective_days'
                break
            sales = sum(number(day['sales']) for day in days if day['date'] not in excluded and day['sales'] is not None)
            average += sales / (len(days) - len(excluded))
            value['excluded_days'] += len(excluded)
        else:
            if average > 0:
                value.update(avg_daily_sales=float(average), days=float(number(value['inventory']) / average), adjustment_state='applied')


def apply_decision(person, row, rules, ctx):
    entry = ctx['suspensions'].get(person['user_id'])
    if not entry:
        return
    shops = {str(shop['sid']): shop['name'] for shop in person['shops']}
    row['suspension'] = dict(version=entry.id, scope_changed=entry.payload['scope_hash'] != person['scope_hash'],
        entries=[dict(sid=sid, shop=shops[sid], dates=dates) for sid, dates in entry.payload['entries'].items() if sid in shops],
        reason=entry.payload['reason'], recorded_at=entry.created_at.isoformat(timespec='seconds'))
    row['criteria_met'] = row['eligible']
    values = dict(month=entry.month, user_id=person['user_id'], scope_hash=person['scope_hash'],
        suspension_version=entry.id, rules_version=rules['version'],
        turnover={key:row['turnover'].get(key) for key in ('inventory_date','inventory','total_sales','avg_daily_sales','days','adjustment_state','stale')} if row['turnover'] else None,
        profit=row['lingxing'].get('profit') if row['lingxing'] and row['lingxing']['state'] == 'available' else None)
    token = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    decision = ctx['decisions'].get(person['user_id'])
    valid = bool(decision and decision.payload['evidence_token'] == token
        and decision.actor_id == rules.get('suspension_approver_id') and ctx['policy']['suspension_approver']
        and ctx['policy']['suspension_approver']['active'])
    state = 'approved' if valid and decision.payload['approve'] else 'rejected' if valid else 'pending'
    row['award_review'] = dict(state=state, evidence_token=token, version=decision.id if decision else 0,
        approver_name=(ctx['policy']['suspension_approver'] or {}).get('name'),
        reason=decision.payload['reason'] if valid else None,
        decided_at=decision.created_at.isoformat(timespec='seconds') if valid else None)
    if state == 'rejected':
        row.update(eligible=False, reward=0)
    elif row['criteria_met'] is True and state != 'approved':
        row.update(eligible=None, reward=None)


def selected_person(db, actor, month, inspect, user_id):
    people = evidence_scopes(db, actor, month, inspect, user_id=user_id, include_metrics=False)
    if len(people) != 1:
        fail(403, '未找到完整授权的运营店铺范围')
    return people[0]


def daily_view(db, actor, month, inspect, user_id):
    from mwkj2_api.inventory_router import _get_engine, connect_with_retry
    person = selected_person(db, actor, month, inspect, user_id)
    rules = rules_view(db)
    ctx = context(db, actor, month, [person], rules)
    entry = ctx['suspensions'].get(user_id)
    excluded = entry.payload['entries'] if entry and entry.payload['scope_hash'] == person['scope_hash'] else {}
    version = entry.id if entry else 0
    db.rollback()
    with connect_with_retry(_get_engine()) as conn:
        sales = daily_sales(conn, month, person['shops'])
    return dict(month=month, user_id=user_id, version=version, reason=entry.payload['reason'] if entry else '',
        shops=[dict(sid=str(shop['sid']), name=shop['name'], excluded=excluded.get(str(shop['sid']), []),
                    days=sales[str(shop['sid'])]) for shop in person['shops']], **ctx['policy'])


def save_suspension(db, actor, month, inspect, body):
    
    fail(403, '日销量仅供查看，不能标记或修改停用日期')


def decide_award(db, actor, month, inspect, body):
    from monthly_targets.performance import cached_profits, performance_view
    rules = rules_view(db)
    if not policy(db, actor, rules)['can_decide_suspension']:
        fail(403, '仅指定的停用店铺奖励确认人可决定奖励，管理员不可代批')
    if not body.reason.strip():
        fail(422, '请填写奖励确认说明')
    view = performance_view(db, actor, month, inspect, body.user_id)
    if len(view['rows']) != 1 or not view['rows'][0].get('suspension'):
        fail(403, '未找到可核对的停用登记')
    row = view['rows'][0]
    if row['award_review']['evidence_token'] != body.evidence_token:
        fail(409, '利润、周转或停用天已变化，请刷新后确认')
    if body.approve and (row['criteria_met'] is not True or row['suspension']['scope_changed']):
        fail(422, '资料未齐或未满足联合条件，不能确认发放')
    guard(db)
    fresh_rules = rules_view(db)
    current = latest(db, month, 'performance_suspension', [row]).get(body.user_id)
    if fresh_rules['version'] != rules['version'] or not current or current.id != row['suspension']['version']:
        fail(409, '规则或停用登记已变化，请刷新核对')
    if not policy(db, actor, fresh_rules)['can_decide_suspension']:
        fail(403, '奖励确认人配置已变化')
    current_profit = cached_profits(db, month, [row]).get(body.user_id) or {}
    viewed_profit = row.get('lingxing') or {}
    if (current_profit.get('state'), current_profit.get('profit')) != (viewed_profit.get('state'), viewed_profit.get('profit')):
        fail(409, '领星利润已变化，请刷新后确认')
    decision = latest(db, month, 'performance_award_decision', [row]).get(body.user_id)
    if (decision.id if decision else 0) != body.version:
        fail(409, '奖励决定已变化，请刷新核对')
    log_event(db, actor, month, 'performance_award_decision', dict(user_id=body.user_id,
        evidence_token=body.evidence_token, approve=body.approve, reason=body.reason.strip(),
        suspension_version=current.id, rules_version=rules['version']))
    return dict(ok=True)
