"""BI-only classification; source teams, ownership and historical facts are untouched."""



PRECISION_REPORTING_SHOPS = {
    '13965': 'DEMO-B1D7-UK', '10653': 'DEMO-D074-DE',
    '10652': 'DEMO-1113-UK', '12216': 'DEMO-5068-DE', '12215': 'DEMO-A3D7-UK',
}
def reporting_filter(kind, original, sid_column):
    
    values = ','.join(f"'{sid}'" for sid in PRECISION_REPORTING_SHOPS)
    if kind == 'jp':
        return f'({original} OR {sid_column} IN ({values}))'
    if kind == 'ph':
        return f'({original} AND ({sid_column} IS NULL OR {sid_column} NOT IN ({values})))'
    return original


def reporting_team_condition(kind, team_column, sid_column, params, prefix, teams):
    """Predicate only. Callers must still AND their ACL, owner and status filters."""
    team_keys = []
    for i, team in enumerate(teams):
        key = f'{prefix}{i}'
        params[key] = team
        team_keys.append(f':{key}')
    original = f"{team_column} IN ({','.join(team_keys)})" if team_keys else '1=0'
    return reporting_filter(kind, original, sid_column)


def reporting_kind(team, sid):
    if str(sid) in PRECISION_REPORTING_SHOPS:
        return 'jp'
    if str(team or '').strip() in {'演示人员005', '演示人员046', '演示人员015'}:
        return 'jp'
    if str(team or '').strip() in {'演示业务组01', '演示业务组02', '演示业务组03', '演示业务组04', '演示业务组05', 'PH', '数字化'}:
        return 'ph'
    return None
