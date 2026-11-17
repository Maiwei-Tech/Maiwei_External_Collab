"""Sidebar progress reads the same published targets and scopes as the workbench."""
from monthly_targets.data import load_context, metric
from monthly_targets.models import MonthlyTarget


def personal_progress(db, user, month, shop=None, group_type=None):
    stored = [dict(month=row.month, user_id=row.user_id, name=row.name, site=row.site,
                   team=row.team, leader=row.leader, shops=row.shops,
                   formal=float(row.formal) if row.formal is not None else None)
              for row in db.query(MonthlyTarget).filter_by(month=month).all()]
    db.rollback()
    context = load_context(db, user, month, stored, lookback=0)
    rows = {(row['user_id'], row['site']): row for row in context['roster']}
    rows.update({(row['user_id'], row['site']): row for row in context['visible_frozen']})
    operators = []
    for row in rows.values():
        if group_type == 'ph-au' and row['site'] != 'AU':
            continue
        names = {item['name'] for item in row['shops']}
        if shop and shop != 'all' and shop not in names:
            continue
        partial = shop and shop != 'all' and names != {shop}
        formal = row.get('formal')
        actual = metric(context, row['shops'], month)
        operators.append(dict(operator=row['name'], site=row['site'],
            target=dict(month=month, profitCny=formal) if formal is not None and not partial else None,
            actual=dict(profitCny=actual['actual']) if formal is not None and not partial else None,
            as_of=actual['as_of'] if not partial else None,
            status='partial' if partial else 'ready' if formal is not None else 'unset'))
    dates = [row['as_of'] for row in operators if row['as_of']]
    return dict(month=month, as_of=min(dates) if dates else None, operators=operators,
                target_source='published_formal')
