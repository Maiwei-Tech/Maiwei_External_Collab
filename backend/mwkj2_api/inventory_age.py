"""Precision cockpit inventory age, counting each native FBA row once."""

EU_SITES = frozenset({'DE', 'FR', 'IT', 'ES', 'NL', 'BE', 'PL', 'SE', 'IE'})


def _eu_account(members):
    parts = [member.rsplit('-', 1) for member in members]
    if parts and all(len(p) == 2 and p[1] in EU_SITES for p in parts):
        accounts = {p[0] for p in parts}
        if len(accounts) == 1:
            return next(iter(accounts))
    return None


def aggregate_precision_age(rows):
    """Coalesce EU country stock with native shared rows for that account.

    The query uses EXISTS rather than a member JOIN, so a shared physical row
    reaches this function once even if several of its shops are authorized.
    Membership comes from seller_group_name, never an invented sid=0 mapping.
    """
    parsed = [(row, sorted({x.strip() for x in (row['seller_group_name'] or '').split(',') if x.strip()}))
              for row in rows]
    shared_accounts = {_eu_account(members) for row, members in parsed
                       if str(row.get('share_type')) in ('1', '2') and len(members) > 1}
    shared_accounts.discard(None)
    groups = {}
    for row, members in parsed:
        if not members:
            continue
        account = _eu_account(members)
        name = f'{account}-EU（泛欧共享）' if account in shared_accounts else ' / '.join(members)
        item = groups.setdefault(name, {'name': name, 'total': 0.0, 'overAge': 0.0})
        item['total'] += float(row['total'] or 0)
        item['overAge'] += float(row['over_age'] or 0)
    for item in groups.values():
        item['rate'] = round(item['overAge'] / item['total'] * 100, 2) if item['total'] > 0 else 0
    return list(groups.values())
