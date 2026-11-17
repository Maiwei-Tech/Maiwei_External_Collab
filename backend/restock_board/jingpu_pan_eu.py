"""Group authorized precision offers by their native Pan-EU inventory pool."""
from sqlalchemy import text

EU_SITES = frozenset({'DE', 'FR', 'IT', 'ES', 'NL', 'BE', 'PL', 'SE', 'IE'})
STOCK_FIELDS = {
    'fba': 'afn_fulfillable_quantity', 'reserved': 'afn_reserved_quantity',
    'fbaInboundWorking': 'afn_inbound_working_quantity',
    'fbaInboundShipped': 'afn_inbound_shipped_quantity',
    'fbaInboundReceiving': 'afn_inbound_receiving_quantity',
}


def european_shop(shop):
    parts = str(shop or '').rsplit('-', 1)
    return f'{parts[0]}-欧洲' if len(parts) == 2 and parts[1] in EU_SITES else str(shop or '')


def european_shop_members(shop):
    parts = str(shop or '').rsplit('-', 1)
    if len(parts) == 2 and (parts[1] == '欧洲' or parts[1] in EU_SITES):
        return [f'{parts[0]}-{site}' for site in sorted(EU_SITES)]
    return None


def _offer(row):
    return (str(row.get('asin') or '').strip().upper(),
            str(row.get('sku') or row.get('seller_sku') or '').strip().casefold())


def _members(row):
    return tuple(sorted({x.strip() for x in str(row.get('seller_group_name') or '').split(',') if x.strip()}))


def _native_pools(conn, rows):
    
    offers = sorted({(str(row.get('asin') or '').strip().upper(),
                      str(row.get('sku') or row.get('seller_sku') or '').strip())
                     for row in rows if all(_offer(row))})
    stock = []
    for offset in range(0, len(offers), 500):
        params, pairs = {}, []
        for index, (asin, sku) in enumerate(offers[offset:offset + 500]):
            params.update({f'a{index}': asin, f'm{index}': sku})
            pairs.append(f'(:a{index}, :m{index})')
        stock.extend(dict(row) for row in conn.execute(text(f'''
            SELECT /*+ MAX_EXECUTION_TIME(3000) */ name, seller_group_name, share_type,
                   asin, seller_sku, fnsku, sync_time,
                   {', '.join(STOCK_FIELDS.values())}
            FROM fba_v2 WHERE (asin, seller_sku) IN ({','.join(pairs)})
        '''), params).mappings())
    return stock


def collapse_jingpu_europe(conn, rows, *, search_terms=()):
    """Keep a real authorized German offer as the action identity, never a fake SID.

    Country sales are additive; native physical inventory rows are counted once.
    A missing German permission never widens the caller's authorized candidate set.
    """
    from .jingpu_queue import listing_quantity

    europe = [row for row in rows if european_shop(row.get('shop')) != row.get('shop')]
    stocks = _native_pools(conn, europe) if europe else []
    pools, stock_by_offer = {}, {}
    for stock in stocks:
        stock_by_offer.setdefault(_offer(stock), []).append(stock)
        members = _members(stock)
        display = {european_shop(member) for member in members}
        if (str(stock.get('share_type')) in ('1', '2') and len(members) > 1
                and len(display) == 1 and next(iter(display)).endswith('-欧洲')):
            pools.setdefault(_offer(stock), set()).add(members)
    
    pools = {offer: {members for members in groups
                    if not any(set(members).intersection(other) for other in groups if other != members)}
             for offer, groups in pools.items()}
    grouped = {}
    for row in rows:
        matches = [members for members in pools.get(_offer(row), ()) if row.get('shop') in members]
        if len(matches) == 1:
            key = (matches[0], *_offer(row), row.get('localSku'), row.get('operator'))
        else:
            key = ('offer', row.get('sid'), *_offer(row), row.get('localSku'))
        grouped.setdefault(key, []).append(row)
    result = []
    for key, members in grouped.items():
        if search_terms and not any(term.casefold() in str(member.get(field) or '').casefold()
                for member in members for term in search_terms
                for field in ('asin', 'sku', 'localSku', 'name')):
            continue
        primary = min(members, key=lambda row: (not str(row.get('shop')).endswith('-DE'),
                                                str(row.get('shop')), str(row.get('sid'))))
        row = dict(primary, displayShop=european_shop(primary.get('shop')))
        if key[0] == 'offer':
            result.append(row)
            continue
        native_members = key[0]
        row.update(panEu=True, panEuMembers=[{
            'sid': str(member['sid']), 'shop': member['shop'], 'asin': member['asin'],
            'sellerSku': member.get('sellerSku') or member.get('sku'), 'localSku': member.get('localSku'),
        } for member in members])
        unique = {(str(member['sid']), *_offer(member)): member for member in members}
        complete = len(unique) == len(members) and set(native_members) == {member['shop'] for member in members}
        for field in ('s7', 's14', 's30', 's90'):
            values = [listing_quantity(member.get(field)) for member in unique.values()]
            row[field] = sum(values) if complete and all(v is not None for v in values) else None
        row['panEuSalesComplete'] = complete and row['s7'] is not None
        row.update(rate=row['s30'] / 30 if row['s30'] is not None else None,
                   rateSource='授权泛欧成员Listing近30天销量合计÷30', rateWindow='泛欧近30日均',
                   salesSource='pan_eu_listing')
        physical = [stock for stock in stock_by_offer.get(_offer(row), ())
                    if str(stock.get('share_type')) in ('1', '2') and _members(stock) == native_members]
        identities = [(stock.get('name'), _members(stock), stock.get('fnsku')) for stock in physical]
        distinct = len(identities) == len(set(identities))
        for target, source in STOCK_FIELDS.items():
            quantities = [listing_quantity(stock.get(source)) for stock in physical]
            row[target] = sum(quantities) if physical and distinct and all(v is not None for v in quantities) else None
        synced = [str(stock['sync_time']) for stock in physical if stock.get('sync_time')]
        row['inventoryEvidence'] = dict(available=row['fba'] is not None,
            shared=True, source='fba_v2_seller_group', fetchedAt=min(synced) if synced else None,
            note='当前泛欧共享库存池')
        row['stockDays'] = row['fba'] / row['rate'] if complete and row['fba'] is not None and row['rate'] else None
        result.append(row)
    return result
