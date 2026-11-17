"""Management BI comparisons from the already authorized daily source only."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from monthly_targets.domain import money, month_start, shift_month


def _total(sids, period, cutoff, daily, rates):
    if cutoff is None:
        return None, '该月份暂无利润记录'
    total = Decimal(0)
    for sid in sids:
        rows = daily.get((sid, period), [])
        selected = [row for row in rows if str(row['day'])[:10] <= cutoff]
        for row in selected:
            currency = str(row['currency'] or '').upper()
            candidates = rates.get((period, currency), set())
            rate = Decimal(1) if currency in {'CNY', 'RMB'} else next(iter(candidates)) if len(candidates) == 1 else None
            value = Decimal(str(row['profit'])) if row['profit'] is not None else None
            if rate is None or value is None or not value.is_finite() or row['missing']:
                return None, '利润或月汇率缺失/冲突，不能合计'
            total += value * rate
    return float(money(total)), ''


def _comparison(sids, month, daily, rates, invalid):
    previous = shift_month(month, -1)
    last = (month_start(month) - timedelta(days=1)).isoformat()
    current = [daily.get((sid, month), []) for sid in sids]
    
    cutoff = max((str(row['day'])[:10] for rows in current for row in rows), default=None)
    previous_cutoff = date.fromisoformat(last).replace(day=min(int(cutoff[-2:]), int(last[-2:]))).isoformat() if cutoff else None
    actual, current_reason = _total(sids, month, cutoff, daily, rates)
    full, full_reason = _total(sids, previous, last, daily, rates)
    same, same_reason = _total(sids, previous, previous_cutoff, daily, rates)
    coverage = {}
    for key, period, end in [('actual', month, cutoff), ('previous_actual', previous, last),
                              ('previous_same_period', previous, previous_cutoff)]:
        count = sum(any(str(row['day'])[:10] <= end for row in daily.get((sid, period), []))
                    for sid in sids) if end else 0
        coverage[key] = dict(shop_count=count, total_shop_count=len(sids))
    if invalid:
        actual = full = same = None
        current_reason = '当前店铺、团队或负责人归属不完整或重复冲突，请先核对'
    change = float(money(Decimal(str(actual)) - Decimal(str(same)))) if actual is not None and same is not None else None
    rate = change / same if change is not None and same > 0 else None
    reasons = []
    for reason in (current_reason, '上月整月：' + full_reason if full_reason else '',
                   '上月同期：' + same_reason if same_reason else ''):
        if reason and reason not in reasons:
            reasons.append(reason)
    if change is not None and same <= 0:
        reasons.append('上月同期利润为零或负数，仅比较增减金额，不计算涨跌比例')
    return dict(actual=actual, as_of=cutoff, current_start=month + '-01',
                previous_actual=full, previous_complete=full is not None,
                previous_same_period=same, previous_as_of=previous_cutoff,
                previous_start=previous + '-01', previous_end=last,
                change=change, change_rate=rate, reason='；'.join(reasons),
                previous_same_period_reason=current_reason if invalid else same_reason,
                coverage=coverage, basis='available_records')


def _bucket(sids, month, daily, rates, invalid):
    result = _comparison(sids, month, daily, rates, invalid)
    result['partial'] = None
    return result


def management_overview(roster, month, source, leader=None):
    """Each bucket uses a deduplicated current roster, never frozen formal scopes."""
    sites, teams = defaultdict(set), defaultdict(set)
    invalid_sites, invalid_teams = set(), set()
    assignments = defaultdict(set)
    for row in roster:
        for shop in row['shops']:
            assignments[str(shop['sid'])].add((row['user_id'], row['site'], row['team'], row['leader'], shop['name']))
    for row in roster:
        if leader and leader != 'all' and row['leader'] != leader:
            continue
        site, team = row['site'], row['team'] or '归属待核'
        sites[site].update(str(shop['sid']) for shop in row['shops'])
        teams[team].update(str(shop['sid']) for shop in row['shops'])
        invalid = not all(row.get(key) for key in ('team', 'leader', 'shops')) or any(
            len(assignments[str(shop['sid'])]) != 1 for shop in row['shops'])
        if invalid:
            invalid_sites.add(site)
            invalid_teams.add(team)
    daily, rates = source.get('daily', {}), source.get('rates', {})
    all_sids = set().union(*sites.values()) if sites else set()
    return dict(scope='authorized_assessment', month=month, previous_month=shift_month(month, -1),
                leader=leader or 'all', basis='当前授权考核运营店铺（不含组长），按当前归属对比BI利润',
                total=_bucket(all_sids, month, daily, rates, bool(invalid_sites)) if all_sids else None,
                sites=[dict(site=site, **_bucket(sids, month, daily, rates, site in invalid_sites)) for site, sids in sorted(sites.items())],
                teams=[dict(team=team, **_bucket(sids, month, daily, rates, team in invalid_teams)) for team, sids in sorted(teams.items())])


def management_target_overview(rows, month, source, leader=None, previous_rows=None):
    """Published targets and BI profit share the same authorized frozen scopes."""
    targets = {(row['user_id'], row['site']): row for row in rows
               if row.get('formal') is not None and (not leader or leader == 'all' or row['leader'] == leader)}
    selected = list(targets.values())
    result = management_overview(selected, month, source, leader)
    result.update(scope='authorized_targets', basis='已下发正式拔高目标及其留存店铺范围')
    previous_selected = list({(r['user_id'], r['site']): r for r in previous_rows or []
        if r.get('formal') is not None and (not leader or leader == 'all' or r['leader'] == leader)}.values())
    for key, field in [('sites', 'site'), ('teams', 'team')]:
        present = {bucket[field] for bucket in result[key]}
        for name in sorted({r[field] for r in previous_selected} - present):
            result[key].append(dict(_comparison(set(), month, {}, {}, False),
                                    **{field: name}, previous_actual=None, previous_complete=False))
    if result['total'] is None and previous_selected:
        result['total'] = _comparison(set(), month, {}, {}, False)
        result['total'].update(previous_actual=None, previous_complete=False)
    for key, field in [('sites', 'site'), ('teams', 'team'), ('total', None)]:
        buckets = result[key] if field else [result['total']] if result['total'] else []
        for bucket in buckets:
            members = [row for row in selected if field is None or row[field] == bucket[field]]
            formal = float(money(sum((Decimal(str(row['formal'])) for row in members), Decimal(0)))) if members else None
            previous_targets = []
            previous_actuals = []
            previous_formal_count = 0
            for row in members if previous_rows is None else []:
                prior = row.get('last_month') or {}
                historical = prior.get('historical_comparison') or {}
                if prior.get('target') is not None:
                    previous_targets.append(Decimal(str(prior['target'])))
                    previous_actuals.append(prior.get('actual') if prior.get('complete') else None)
                    previous_formal_count += 1
                elif historical.get('scope_matches') is True and historical.get('target') is not None:
                    previous_targets.append(Decimal(str(historical['target'])))
                    previous_actuals.append(historical.get('reported_actual'))
            if previous_rows is not None:
                previous_members = [r for r in previous_selected if field is None or r[field] == bucket[field]]
                previous_targets = [Decimal(str(r['formal'])) for r in previous_members]
                previous_actuals = [r.get('target_actual') for r in previous_members]
                previous_formal_count = sum(r.get('target_kind') == 'formal' for r in previous_members)
            previous_target = float(money(sum(previous_targets, Decimal(0)))) if previous_targets else None
            previous_target_actual = float(money(sum((Decimal(str(value)) for value in previous_actuals), Decimal(0)))) \
                if previous_actuals and all(value is not None for value in previous_actuals) else None
            actual = bucket['actual']
            bucket.update(formal=formal, target_count=len(members),
                          previous_target=previous_target, previous_target_count=len(previous_targets),
                          previous_formal_count=previous_formal_count,
                          previous_target_actual=previous_target_actual,
                          previous_target_rate=previous_target_actual / previous_target
                              if previous_target_actual is not None and previous_target is not None and previous_target > 0 else None,
                          previous_target_met=previous_target_actual >= previous_target
                              if previous_target_actual is not None and previous_target is not None else None,
                          target_rate=actual / formal if actual is not None and formal is not None and formal > 0 else None,
                          target_gap=float(money(Decimal(str(formal)) - Decimal(str(actual)))) if actual is not None and formal is not None else None)
    return result
