"""Monthly target profit comparisons use the shared OrderProfit receipts.

Read the goal's authorized retained shops. Never rewrite archived spreadsheet
facts, target amounts, confirmation, historical awards or settlement evidence.
"""
from collections import defaultdict

from monthly_targets.data import load_context
from monthly_targets.history import historical_comparison, historical_results
from monthly_targets.models import MonthlyTarget
from monthly_targets.performance import cached_profits, profit_total, signature


def group_scopes(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['user_id']].append(row)
    result = []
    for uid, targets in grouped.items():
        shops = [shop for target in targets for shop in target['shops']]
        if not shops or any(not all(s.get(k) for k in ('sid','name','team','leader')) for s in shops):
            continue
        if len({str(s['sid']) for s in shops}) != len(shops):
            continue
        result.append(dict(user_id=uid, shops=shops, scope_hash=signature(shops), targets=targets))
    return result


def target_scopes(db, actor, month, inspect, user_id):
    if not inspect and user_id != actor.id:
        return []
    stored = [dict(month=month, user_id=r.user_id, site=r.site, name=r.name,
        team=r.team, leader=r.leader, shops=r.shops) for r in db.query(MonthlyTarget).filter_by(
            month=month, user_id=user_id).all()]
    historical = historical_results(db, month)
    db.rollback()
    context = load_context(db, actor, month, stored, include_metrics=False, lookback=0)
    if {(r['user_id'],r['site']) for r in stored} - {
            (r['user_id'],r['site']) for r in context['visible_frozen']}:
        return []  
    rows = {(r['user_id'],r['site']):r for r in context['roster'] if r['user_id'] == user_id}
    rows.update({(r['user_id'],r['site']):r for r in context['visible_frozen'] if r['user_id'] == user_id})
    for key, row in rows.items():
        original = historical.get(key)
        if original and not historical_comparison(row['shops'],dict(actual=None,complete=False),original)['scope_matches']:
            return []  
    return group_scopes(rows.values())


def project_profit(target, source):
    if not source:
        return None
    wanted = {str(s['sid']) for s in target['shops']}
    items = [item for item in source.get('shops',[]) if str(item['sid']) in wanted]
    try:
        total = profit_total(target['shops'],items)
    except (KeyError,TypeError,ValueError):
        return None
    return dict({**total, 'state':source['state'] if source['state'] not in ('available','empty') else total['state']},
        queried_at=source.get('queried_at'), last_attempt=source.get('last_attempt'),
        start=source.get('start'), end=source.get('end'), currency='CNY',
        shops=items, source='lingxing.OrderProfit.gross_profit')


def attach_profits(db, month, rows):
    people = group_scopes(rows)
    cached = cached_profits(db, month, people) if people else {}
    for row in rows:
        row['lingxing_profit'] = project_profit(row,cached.get(row['user_id']))


def synchronize_targets(db, actor, month, inspect, user_id):
    from monthly_targets.performance_sync import synchronize
    captured = []
    def read_scopes():
        people = target_scopes(db, actor, month, inspect, user_id)
        captured[:] = people
        return people
    result = synchronize(db,actor,month,inspect,user_id,scope_reader=read_scopes)
    source = {row['user_id']:row for row in result['rows']}
    return dict(ok=True,cached=result['cached'],rows=[dict(user_id=person['user_id'],site=target['site'],
        lingxing_profit=project_profit(target,source.get(person['user_id'])))
        for person in captured for target in person['targets']])
