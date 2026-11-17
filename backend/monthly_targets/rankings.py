"""Read-only target-difference standings from already authorized view rows."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from monthly_targets.domain import money, month_start


def _amount(value):
    try:
        number = Decimal(str(value))
        return money(number) if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _as_of(value, month):
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return value if parsed.isoformat() == value and value[:7] == month else None


def current_rankings(rows, rules, month, complete_scope, can_inspect=False):
    """A local comparison never grants company rank, reward or settlement access."""
    month_start(month)
    result, sites = {}, defaultdict(list)
    for row in rows:
        key = (row['user_id'], row['site'])
        actual, formal = _amount(row.get('actual')), _amount(row.get('formal'))
        excess = actual - formal if actual is not None and formal is not None else None
        as_of = _as_of(row.get('as_of'), month)
        result[key] = dict(month=month, site=row['site'], metric='actual_minus_formal',
            as_of=as_of, excess=float(excess) if excess is not None else None,
            rank=None, full_rank=None, tied=False, comparable_count=0, pending_count=0,
            scope='unavailable', reason='本站未参与本月排名')
        if row['site'] in rules['sites']:
            if formal is None:
                reason = '正式目标待下发或无效，暂不参与排名'
            elif actual is None:
                reason = 'BI利润待核，暂不参与排名'
            elif as_of is None:
                reason = '利润截至日期缺失、无效或不属于本月，暂不参与排名'
            else:
                reason = ''
            sites[row['site']].append((key, excess, as_of, reason))
    for entries in sites.values():
        comparable = [entry for entry in entries if not entry[3]]
        pending_count = len(entries) - len(comparable)
        dates = {entry[2] for entry in entries if entry[2] is not None}
        unavailable = ('当前授权或名册范围不完整，暂不提供站点名次' if not complete_scope and not can_inspect
            else '本站利润截至日期不一致，暂不排名' if len(dates) > 1
            else '可比人数不足2人，暂不排名' if len(comparable) < 2 else '')
        scope = 'full_site' if complete_scope and pending_count == 0 else 'authorized_comparable'
        counts = Counter(entry[1] for entry in comparable)
        ranks = {}
        for index, (_, excess, _, _) in enumerate(sorted(comparable, key=lambda entry: -entry[1])):
            ranks.setdefault(excess, index + 1)  
        for key, excess, _, reason in entries:
            row = result[key]
            row.update(comparable_count=len(comparable), pending_count=pending_count,
                       reason=reason or unavailable)
            if reason or unavailable:
                continue
            rank = ranks[excess]
            row.update(rank=rank, full_rank=rank if scope == 'full_site' else None,
                tied=counts[excess] > 1, scope=scope,
                reason='本站全员按正式目标与BI实际差额暂排，含未达标，非奖金排名'
                    if scope == 'full_site' else '仅当前可见可比记录暂排，含未达标，非全站或奖金排名')
    return result
