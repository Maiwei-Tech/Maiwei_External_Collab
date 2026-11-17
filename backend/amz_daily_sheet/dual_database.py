"""Read daily quantities, site revenue and FBA stock from the existing business DB."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, text

from .collector import SCOPE_PAN_EU, SCOPE_SELF, fba_warehouse_clause, fetch_fba, sales_shop_clause
from .dual_sources import ASIN, DualData, EU_MARKETS
from .weekly_rules import AMAZON_MARKETS

CHANNELS = {market: 'Amazon.' + market.lower() for market in EU_MARKETS | {'UK'}}
CHANNELS.update(UK='Amazon.co.uk', BE='Amazon.com.be')


def _number(value, label):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f'数据库{label}为空或无效') from None
    if not result.is_finite():
        raise ValueError(f'数据库{label}无效')
    return result


def _members(shops, name):
    main = [row for row in shops if row['Shop_Name'] == name]
    if len(main) != 1 or main[0]['Store_status'] != '正常':
        raise ValueError('数据库店铺未唯一匹配正常店铺')
    prefix, site = name.rsplit('-', 1)
    if site not in EU_MARKETS | {'UK'} or AMAZON_MARKETS.get(main[0]['marketplace_id']) != site:
        raise ValueError('数据库店铺与站点不匹配')
    members = [row for row in shops if row['Shop_Name'].rsplit('-', 1)[0] == prefix
               and (row['Shop_Name'] == name if site == 'UK'
                    else row['Shop_Name'].rsplit('-', 1)[-1] in EU_MARKETS)]
    if len({str(row['sid']) for row in members}) != len(members):
        raise ValueError('数据库店铺 sid 重复')
    if any(AMAZON_MARKETS.get(row['marketplace_id']) != row['Shop_Name'].rsplit('-', 1)[-1]
           for row in members):
        raise ValueError('数据库分站与站点标识不匹配')
    return members


def collect_database(shops, sale_rows, stock_rows, name, *, fba_by_msku=None):
    members = _members(shops, name)
    by_sid = {str(row['sid']): row for row in members}
    sales, amounts = defaultdict(int), defaultdict(Decimal)
    markets = {}
    for row in sale_rows:
        member = by_sid.get(str(row['sid']))
        if member is None:
            continue
        if row['shop_name'] != member['Shop_Name']:
            raise ValueError('数据库销量的 sid 与店铺名不一致')
        asin = str(row['ASIN'] or '').strip()
        if not ASIN.fullmatch(asin):
            raise ValueError('数据库销量含无效 ASIN')
        currency = str(row['currency'] or '').strip()
        if currency not in {'EUR', 'GBP', 'PLN', 'SEK'}:
            raise ValueError('数据库销量缺少有效原币币种')
        quantity = _number(row['Sales'], '销量')
        if quantity < 0 or quantity != quantity.to_integral_value():
            raise ValueError('数据库销量不是非负整数')
        amount = _number(row['Revenue'], '销售额').quantize(Decimal('0.01'))
        channel = CHANNELS[member['Shop_Name'].rsplit('-', 1)[-1]]
        key = (channel, currency, asin)
        count, revenue = markets.get(key, (0, Decimal(0)))
        markets[key] = count + int(quantity), revenue + amount
        sales[asin] += int(quantity)
        amounts[asin] += amount

    identities = defaultdict(set)
    transfers = defaultdict(int)
    asin_by_msku = defaultdict(set)
    unavailable = set()
    prefix = name.split('-', 1)[0]
    for row in stock_rows:
        if str(row['sid']) not in by_sid:
            continue
        warehouse = str(row['Warehouse'] or '')
        if not warehouse.startswith(name if name.endswith('-UK') else prefix):
            continue
        if not name.endswith('-UK') and warehouse.startswith(prefix + '-UK'):
            continue
        asin = str(row['ASIN'] or '').strip()
        if not ASIN.fullmatch(asin):
            continue
        msku = row['MSKU']
        if not msku or msku not in (fba_by_msku or {}):
            unavailable.add(asin)
            continue
        try:
            value = _number(row['FBA_Available'], 'FBA可售库存')
            transfer = _number(row['Pending_Transfer'], 'FBA调拨可买库存')
            if any(v < 0 or v != v.to_integral_value() for v in (value, transfer)):
                raise ValueError('库存无效')
        except ValueError:
            unavailable.add(asin)
            continue
        identities[asin].add(msku)
        asin_by_msku[msku].add(asin)
        transfers[msku] += int(transfer)
    for asins in asin_by_msku.values():
        if len(asins) > 1:
            unavailable.update(asins)
    
    
    
    
    stock = {asin: sum(fba_by_msku[msku][0] + transfers[msku] for msku in mskus)
             for asin, mskus in identities.items() if asin not in unavailable}
    ambiguous = unavailable
    return DualData(dict(sales), dict(amounts), markets, stock, ambiguous, None)


def fetch_database_data(conn, name, day):
    prefix = name.rsplit('-', 1)[0]
    shops = [dict(row) for row in conn.execute(text(
        'SELECT Shop_Name,sid,marketplace_id,Store_status FROM amz_shop_list WHERE Shop_Name LIKE :prefix'
    ), {'prefix': prefix + '-%'}).mappings()]
    members = _members(shops, name)
    
    sids = [str(row['sid']) for row in members]
    scope = SCOPE_SELF if name.endswith('-UK') else SCOPE_PAN_EU
    sales_clause, sales_params = sales_shop_clause(name, scope)
    sales = conn.execute(text(
        'SELECT sid,shop_name,ASIN,currency,SUM(Sales) AS Sales, '
        'SUM(CAST(Revenue AS DECIMAL(20,4))) AS Revenue FROM sale_all '
        'WHERE sid IN :sids AND order_time=:day AND ' + sales_clause +
        ' AND ASIN IS NOT NULL AND ASIN <> \'\' '
        'GROUP BY sid,shop_name,ASIN,currency'
    ).bindparams(bindparam('sids', expanding=True)), {**sales_params, 'sids': sids, 'day': day}).mappings().all()
    stock_clause, stock_params = fba_warehouse_clause(name)
    stock = conn.execute(text(
        'SELECT sid,Warehouse,ASIN,MSKU,FBA_Available,Pending_Transfer FROM fba WHERE sid IN :sids AND ' + stock_clause
    ).bindparams(bindparam('sids', expanding=True)), {**stock_params, 'sids': sids}).mappings().all()
    fba = fetch_fba(conn, name, shop_sids=sids)
    return collect_database(shops, sales, stock, name, fba_by_msku=fba)
