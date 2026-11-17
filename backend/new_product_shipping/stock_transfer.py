"""Record a same-operator shop transfer in a shipment plan, never move ERP stock."""
from collections import defaultdict
from fastapi import HTTPException
from sqlalchemy import bindparam, text
from .service import warehouse_stock


def attach(conn, destinations, rows):
    eligible = [r for r in rows if r.get('planning_mode') == 'manual'
                and r['status'] in {'可发货', '无仓库可用库存', '待处理计划已占用可发量'}
                and type(r.get('max_quantity')) is int and type(r.get('remaining')) is int]
    if not eligible:
        return rows
    if not any(any(sid != str(r['sid']) and d['operator'].strip() == r['operator'].strip()
                   for sid, d in destinations.items()) for r in eligible):
        return rows
    skus = sorted({r['sku'] for r in eligible})
    links = defaultdict(set)
    query = text("SELECT sid,local_sku,seller_sku,asin,fnsku FROM listing WHERE sid IN :sids AND local_sku IN :skus AND is_delete='0'").bindparams(bindparam('sids', expanding=True), bindparam('skus', expanding=True))
    for r in conn.execute(query, dict(sids=list(destinations), skus=skus)).mappings():
        if r['seller_sku'] and r['asin']:
            links[(str(r['sid']), r['local_sku'].casefold())].add((r['seller_sku'], r['asin'], r['fnsku'] or ''))
    stocks = defaultdict(list)
    products = defaultdict(set)
    query = text('SELECT sku,wid,seller_id,fnsku,product_id,product_valid_num,cangku_name FROM cangku WHERE sku IN :skus').bindparams(bindparam('skus', expanding=True))
    for r in conn.execute(query, dict(skus=skus)).mappings():
        stocks[(r['sku'].casefold(), str(r['wid']), str(r['seller_id']))].append(dict(r))
        products[(r['sku'].casefold(), str(r['wid']))].add(str(r['product_id'] or '').strip())
    for row in eligible:
        sources = []
        reserved = row.get('global_pending_reserved')
        if type(reserved) is not int or reserved < 0:
            continue
        product_ids = products[(row['sku'].casefold(), str(row['wid']))]
        if len(product_ids) != 1 or '' in product_ids:
            continue
        for sid, shop in destinations.items():
            if sid == str(row['sid']) or shop['operator'].strip() != row['operator'].strip():
                continue
            offers = links[(sid, row['sku'].casefold())]
            if len(offers) != 1:
                continue
            fnsku = next(iter(offers))[2]
            parts = warehouse_stock(stocks[(row['sku'].casefold(), str(row['wid']), sid)], sid, fnsku)
            available = parts['available']
            if type(available) is not int or available <= reserved:
                continue
            sources.append(dict(sid=sid, shop=shop['name'], available=available-reserved,
                                fnsku=fnsku, relabel=bool(fnsku and fnsku != row['fnsku'])))
        row['transfer_sources'] = sources
    return rows


def apply(items, selections, manual):
    indexed = {r['key']: r for r in items}
    requested = defaultdict(list)
    for choice in selections:
        if choice.transfer_source_sid:
            if not manual:
                raise HTTPException(422, '跨店调拨记录仅用于自主发货计划')
            requested[choice.key].append(choice)
    for key, choices in requested.items():
        row = indexed.get(key)
        if row is None or row.get('max_quantity') is None or row.get('remaining') is None:
            raise HTTPException(409, '调拨目标库存或链接待核，请刷新后核对')
        sids = {c.transfer_source_sid for c in choices}
        if len(sids) != 1:
            raise HTTPException(422, '同一商品同仓请选择一个调出店铺')
        source = next((s for s in row.get('transfer_sources', []) if s['sid'] in sids), None)
        amount = sum(c.transfer_quantity for c in choices)
        total = sum(c.quantity for c in selections if c.key == key)
        if len(choices) != 1 or sum(c.key == key for c in selections) != 1:
            raise HTTPException(422, '调拨商品同仓请保留一行，避免跨渠道重复记录')
        if not source or amount <= 0 or amount > source['available'] or amount > total:
            raise HTTPException(409, '调出店铺、权限或可调拨库存已变化，请刷新后核对')
        
        row['transfer_record'] = dict(source_sid=source['sid'], source_shop=source['shop'],
                                     target_shop=row['shop'], quantity=amount, relabel=source['relabel'])
        row['allocation_note'] = '\n'.join(filter(None, [row.get('allocation_note'), notes([row])]))
        row['max_quantity'] += amount
        row['remaining'] += amount
        row['planned_transfer_quantity'] = amount
        if row['status'] in {'无仓库可用库存', '待处理计划已占用可发量'}:
            row['status'] = '可发货'


def notes(items):
    return '\n'.join(f"跨店调拨安排：{r['sku']}，{r['transfer_record']['source_shop']} → {r['shop']}，"
                     f"{r['transfer_record']['quantity']}件；待仓库实际调拨并核对目标店铺标签，网站未执行库存变更。"
                     for r in items if r.get('transfer_record'))
