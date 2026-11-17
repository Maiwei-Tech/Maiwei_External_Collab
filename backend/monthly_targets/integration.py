"""Overlay fresh published targets outside the existing expensive BI caches."""
from functools import wraps
from decimal import Decimal
import logging

from sqlalchemy.exc import ProgrammingError, OperationalError

from monthly_targets.models import MonthlyTarget

logger = logging.getLogger(__name__)


def _saved_history_goals(db, user, month, rows):
    """Read original-month facts only for the exact authorized assessment scope."""
    from monthly_targets.data import load_context
    from monthly_targets.history import historical_results, _signature

    roster = load_context(db, user, month, include_metrics=False)['roster']
    history = historical_results(db, month)
    goals = {}
    for row in rows:
        scopes = [s for s in roster if s['name'] == row['operator_name']]
        expected = (row.get('absolute') or {}).get('target_shops') or []
        shops = [{'sid': s['sid'], 'name': s.get('shop')} for s in expected]
        if not shops or len({s['user_id'] for s in scopes}) != 1:
            continue
        if _signature(shops) != _signature([shop for s in scopes for shop in s['shops']]):
            continue
        originals = [history.get((s['user_id'], s['site'])) for s in scopes]
        if any(not h or _signature(h['shops']) != _signature(s['shops'])
               for s, h in zip(scopes, originals)):
            continue
        goals[row['operator_name']] = {
            key: float(sum(Decimal(h[key]) for h in originals))
            for key in ('target', 'reported_actual')
        }
    return goals


def with_formal_targets(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        result = function(*args, **kwargs)
        db, user = kwargs.get('db'), kwargs.get('current_user')
        if db is None or user is None:
            return result
        from mwkj2_api.inventory_router import _get_engine, _resolve_sid_filter, connect_with_retry
        rows = [result['watch']] if result.get('watch') else result.get('operators', [])
        names = {r['operator_name'] for r in rows}
        month = str(result.get('as_of', ''))[:7]
        goals = {}
        if names:
            try:
                published = db.query(MonthlyTarget).filter(MonthlyTarget.month == month, MonthlyTarget.name.in_(names)).all()
                allowed = []
                if published:
                    with connect_with_retry(_get_engine()) as conn:
                        allowed = _resolve_sid_filter(user, db, conn)
                for row in published:
                    goals.setdefault(row.name, []).append(row)
            except (ProgrammingError, OperationalError) as exc:
                
                if not any(code in str(exc) for code in ('monthly_targets', '42P01', '1146', 'no such table')):
                    raise
                db.rollback()
                allowed = []
                logger.warning('event=monthly_targets.migration_pending')
        historical = _saved_history_goals(db, user, month, rows) if (result.get('period') or {}).get('historical') and rows else {}
        updated = []
        for r in rows:
            targets = goals.get(r['operator_name'], [])
            absolute = dict(r.get('absolute') or {})
            expected_sites = {s['site'] for s in absolute.get('site_assessments', []) if s.get('site')}
            expected_sites.update(s['site'] for s in absolute.get('target_shops', []) if s.get('site'))
            complete = bool(targets) and len({t.user_id for t in targets}) == 1 and expected_sites.issubset({t.site for t in targets}) and all(
                t.formal is not None and (allowed is None or {str(s['sid']) for s in t.shops}.issubset(set(map(str, allowed)))) for t in targets)
            absolute['personal_goal'] = float(sum(t.formal for t in targets)) if complete else None
            absolute['personal_goal_status'] = '已下发' if complete else '待下发'
            absolute['personal_goal_month'] = month
            absolute['historical_goal'] = historical.get(r['operator_name'])
            updated.append({**r, 'absolute': absolute})
        if result.get('watch'):
            return {**result, 'watch': updated[0]}
        return {**result, 'operators': updated} if 'operators' in result else result
    return wrapped
