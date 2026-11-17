"""Monthly reward evidence. GETs read BI snapshots; only explicit sync reads ERP."""
import calendar
import hashlib
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import text

from auth.models import User, UserAlias
from auth.utils import is_admin
from monthly_targets.data import load_context, metric
from monthly_targets.domain import money
from monthly_targets.models import TargetEvent

DEFAULT_RULES = dict(min_profit=10000, turnover_days=90, tolerance_percent=10, reward=500)
LOCK_KEY = 71241105


def number(value):
    if value is None or isinstance(value, bool):
        raise ValueError('金额或数量缺失')
    try:
        value = Decimal(str(value).replace(',', ''))
        if not value.is_finite():
            raise ValueError('金额或数量无效')
        return value
    except InvalidOperation as exc:
        raise ValueError('金额或数量无效') from exc


def rules_view(db):
    row = db.query(TargetEvent).filter_by(action='performance_rules').order_by(TargetEvent.id.desc()).first()
    rules = dict(row.payload['rules']) if row else dict(DEFAULT_RULES)
    rules.setdefault('suspension_approver_id', None)
    rules['max_turnover_days'] = float(number(rules['turnover_days']) * (1 + number(rules['tolerance_percent']) / 100))
    return dict(version=row.id if row else 0, **rules)


def verdict(profit, turnover, rules):
    profit_met = profit >= rules['min_profit'] if profit is not None else None
    inventory_met = turnover <= rules['max_turnover_days'] if turnover is not None else None
    eligible = False if profit_met is False or inventory_met is False else True if profit_met and inventory_met else None
    return dict(profit_met=profit_met, inventory_met=inventory_met, eligible=eligible,
                reward=rules['reward'] if eligible is True else 0 if eligible is False else None)


def signature(shops):
    packed = sorted((str(s['sid']), s['name'], s['team'], s['leader']) for s in shops)
    return hashlib.sha256(json.dumps(packed, ensure_ascii=False).encode()).hexdigest()


def evidence_scopes(db, actor, month, inspect, user_id=None, leader=None, include_metrics=True):
    """A person-wide turnover/ERP total requires all their current PH shops."""
    from mwkj2_api.inventory_router import _get_engine, connect_with_retry, _resolve_unselected_sid_filter
    from mwkj2_api.reporting_groups import reporting_kind
    
    context = load_context(db, actor, month, lookback=0, include_metrics=include_metrics, performance_only=True)
    users = db.query(User.id, User.full_name).filter(User.is_active.is_(True)).all()
    aliases = db.query(UserAlias.user_id, UserAlias.alias).all()
    identities = defaultdict(set)
    active = {uid for uid, _ in users}
    for uid, name in [*users, *aliases]:
        if uid in active and name:
            identities[str(name).strip()].add(uid)
    complete, snapshot_shops = defaultdict(set), defaultdict(set)
    db.rollback()  
    with connect_with_retry(_get_engine()) as conn:
        allowed = _resolve_unselected_sid_filter(actor, db, conn)
        raw = conn.execute(text("SELECT sid, Merchandising, Marketing_Team, Store_status FROM amz_shop_list WHERE sid IS NOT NULL AND (Store_status IS NULL OR Store_status <> '授权异常')")).mappings().all()
    for shop in raw:
        matched = identities.get(str(shop['Merchandising'] or '').strip(), set())
        if len(matched) == 1 and reporting_kind(shop['Marketing_Team'], shop['sid']) == 'ph':
            uid = next(iter(matched))
            snapshot_shops[uid].add(str(shop['sid']))
            if shop['Store_status'] == '正常':
                complete[uid].add(str(shop['sid']))
    people = {}
    for row in context['roster']:
        uid = row['user_id']
        if (not inspect and uid != actor.id) or (user_id is not None and uid != user_id):
            continue
        if leader and leader != 'all' and row['leader'] != leader:
            continue
        person = people.setdefault(uid, dict(user_id=uid, name=row['name'], teams=set(), shops=[], metrics=[]))
        person['teams'].add(row['team'])
        person['shops'].extend(row['shops'])
        person['metrics'].append(metric(context, row['shops'], month))
    result = []
    for uid, person in people.items():
        sids = {str(s['sid']) for s in person['shops']}
        
        if sids != complete[uid] or (allowed is not None and not sids.issubset(set(map(str, allowed)))):
            continue
        if len(sids) != len(person['shops']) or not all(s.get('team') and s.get('leader') for s in person['shops']):
            continue
        person['team'] = '、'.join(sorted(person.pop('teams')))
        person['scope_hash'] = signature(person['shops'])
        
        person['turnover_scope_complete'] = sids == snapshot_shops[uid]
        person['aliases'] = [name for name, ids in identities.items() if ids == {uid}]
        result.append(person)
    return sorted(result, key=lambda r:(r['team'], r['name']))


def turnover_evidence(conn, month, people):
    rows = conn.execute(text("""SELECT snapshot_date, generated_at, payload
        FROM monthly_turnover_snapshot WHERE target_month=:month
        AND group_type='ph' AND section='merchandising_breakdown'
        ORDER BY snapshot_date DESC, generated_at DESC LIMIT 1"""), {'month':month}).mappings().all()
    if not rows:
        return {}
    source = rows[0]
    try:
        payload = json.loads(source['payload']) if isinstance(source['payload'], str) else source['payload']
    except (ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    try:
        source_month = f"{int(payload.get('year')):04d}-{int(payload.get('month')):02d}"
    except (ValueError, TypeError):
        return {}
    if source_month != month or not isinstance(payload.get('items'), list):
        return {}
    output = {}
    for person in people:
        if not person.get('turnover_scope_complete', True):
            continue
        matches = [r for r in payload['items'] if isinstance(r, dict) and r.get('merchandising') in person['aliases']]
        if len(matches) != 1:
            continue
        entry = matches[0]
        try:
            inventory, sales = number(entry.get('inventory')), number(entry.get('total_sales'))
            if inventory < 0 or sales <= 0:
                continue
            days = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
            value = inventory / (sales / days)
            output[person['user_id']] = dict(days=float(value), inventory=float(inventory),
                total_sales=float(sales), avg_daily_sales=float(sales/days),
                inventory_date=str(payload.get('inventory_date') or ''),
                snapshot_date=str(source['snapshot_date'])[:10], queried_at=str(source['generated_at']),
                stale=str(source['snapshot_date'])[:10] != date.today().isoformat())
        except (ValueError, TypeError):
            continue
    return output


def profit_total(shops, items):
    """A fully paginated response may explicitly contain no rows for a shop."""
    wanted = {str(shop['sid']) for shop in shops}
    if len(items) != len(wanted) or {str(item['sid']) for item in items} != wanted:
        raise ValueError('领星店铺范围不完整')
    total, available, empty = Decimal(0), 0, []
    for item in items:
        if item['state'] == 'no_rows' and item['rows'] == 0 and item['profit'] is None:
            empty.append(str(item['sid']))
        elif item['state'] == 'available' and item['rows'] > 0:
            total += number(item['profit'])
            available += 1
        else:
            raise ValueError('领星利润资料不完整')
    return dict(profit=float(money(total)) if available else None,
        state='available' if available else 'empty', empty_shops=empty)


def normalized_profit(person, row):
    if row and isinstance(row.get('shops'), list):
        try:
            return {**row, **profit_total(person['shops'], row['shops'])}
        except (KeyError, TypeError, ValueError):
            return None
    return row if row and row['state'] == 'available' and row.get('profit') is not None else None


def cached_profits(db, month, people):
    
    
    found = {}
    for person in people:
        uid,scope_hash=person['user_id'],person['scope_hash']
        base=db.query(TargetEvent.action,TargetEvent.payload,TargetEvent.created_at).filter(TargetEvent.month==month,
            TargetEvent.payload['scopes'][str(uid)].as_string()==scope_hash)
        latest=base.filter(TargetEvent.action.in_(['performance_done','performance_error'])).order_by(TargetEvent.id.desc()).first()
        if not latest:
            continue
        success=base.filter(TargetEvent.action=='performance_done').order_by(TargetEvent.id.desc()).first()
        prior=normalized_profit(person,next((r for r in success.payload['rows'] if r['user_id']==uid),None)) if success else None
        if prior is None:
            success=base.filter(TargetEvent.action=='performance_done',
                TargetEvent.payload['complete_scopes'][str(uid)].as_string()==scope_hash).order_by(TargetEvent.id.desc()).first()
            prior=normalized_profit(person,next((r for r in success.payload['rows'] if r['user_id']==uid),None)) if success else None
        attempt=next((r for r in latest.payload.get('rows',[]) if r['user_id']==uid),None) if latest.action=='performance_done' else None
        current=normalized_profit(person,attempt)
        found[uid]={**(prior or dict(profit=None)),
            'state':current['state'] if current else 'incomplete' if attempt and attempt['state']=='available' else attempt['state'] if attempt else 'stale',
            'last_attempt':latest.created_at.isoformat(timespec='seconds')}
    return found


def performance_view(db, actor, month, inspect, user_id=None, leader=None):
    from mwkj2_api.inventory_router import _get_engine, connect_with_retry
    from monthly_targets.performance_suspension import context, adjust_turnovers, apply_decision
    rules = rules_view(db)
    people = evidence_scopes(db, actor, month, inspect, user_id, leader)
    exceptions = context(db, actor, month, people, rules)
    cached = cached_profits(db, month, people)
    db.rollback()
    with connect_with_retry(_get_engine()) as conn:
        turnovers = turnover_evidence(conn, month, people)
        adjust_turnovers(conn, month, people, turnovers, exceptions['suspensions'])
    output = []
    for person in people:
        metrics = person.pop('metrics')
        empty_shops = sum(m.get('empty_shops',0) for m in metrics)
        metrics = [m for m in metrics if not m.get('empty')]
        values = [m['actual'] for m in metrics]
        aligned = len({m['as_of'] for m in metrics}) == 1
        bi = round(sum(values), 2) if values and aligned and all(v is not None for v in values) else None
        known = [m for m in metrics if m['actual'] is not None]
        partial = round(sum(m['actual'] for m in known),2) if known and len({m['as_of'] for m in known})==1 else None
        prior = cached.get(person['user_id'])
        turnover = turnovers.get(person['user_id'])
        fresh_days = turnover['days'] if turnover and not turnover['stale'] and turnover.get('adjustment_state', 'applied') == 'applied' else None
        profit = prior.get('profit') if prior and prior['state']=='available' else None
        row = dict(user_id=person['user_id'],name=person['name'],team=person['team'],
            shops=person['shops'],scope_hash=person['scope_hash'],bi_profit=bi,
            bi_known_profit=partial,bi_known_sites=len(known),bi_total_sites=len(metrics),
            bi_as_of=min((m['as_of'] for m in metrics if m['as_of']),default=None),
            bi_complete=bool(metrics) and all(m['complete'] for m in metrics),
            bi_empty_shops=empty_shops,
            turnover=turnover,lingxing=prior,
            **verdict(profit,fresh_days,rules))
        if prior and prior['state'] == 'empty':
            row.update(profit_met=False,eligible=False,reward=0)
        apply_decision(person, row, rules, exceptions)
        output.append(row)
    return dict(month=month,rules=rules,rows=output,can_manage=inspect,can_configure=is_admin(actor), **exceptions['policy'])
