"""Read-only, shop-scoped last-seven-complete-days product ranking."""
from datetime import timedelta
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, text


def sellable_by_product(rows):
    pools = {}
    for row in rows:
        key = (str(row['sid']), row['ASIN'])
        physical = (row.get('Warehouse'), row.get('MSKU'), row.get('FNSKU'))
        try:
            value = Decimal(str(row.get('FBA_Available')))
            value = int(value) if value.is_finite() and value >= 0 and value == value.to_integral_value() else None
        except (InvalidOperation, ValueError):
            value = None
        quantities = pools.setdefault(key, {})
        if physical in quantities and quantities[physical] != value:
            quantities[physical] = None
        else:
            quantities[physical] = value
    return {key: sum(values.values()) if all(v is not None for v in values.values()) else None
            for key, values in pools.items()}


def product_url(marketplace, asin):
    domains = {'英国': 'amazon.co.uk', '美国': 'amazon.com', '澳大利亚': 'amazon.com.au',
               '德国': 'amazon.de', '法国': 'amazon.fr', '意大利': 'amazon.it',
               '西班牙': 'amazon.es', '加拿大': 'amazon.ca', '日本': 'amazon.co.jp',
               '墨西哥': 'amazon.com.mx', '荷兰': 'amazon.nl', '瑞典': 'amazon.se',
               '波兰': 'amazon.pl', '比利时': 'amazon.com.be', '爱尔兰': 'amazon.ie',
               '阿联酋': 'amazon.ae', '沙特阿拉伯': 'amazon.sa', '新加坡': 'amazon.sg',
               '印度': 'amazon.in', '巴西': 'amazon.com.br', '土耳其': 'amazon.com.tr'}
    domain = domains.get(str(marketplace or '').strip())
    return f'https://www.{domain}/dp/{asin}' if domain and re.fullmatch(r'[A-Z0-9]{10}', asin or '') else ''


def load_top_products(conn, person, sid_filter, group_type, now):
    from .inventory_router import _sid_in_clause, JP_GROUPS, PH_REPORTING_GROUPS
    from .reporting_groups import reporting_team_condition

    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    result = {"startDate": (end - timedelta(days=7)).date().isoformat(),
              "endDate": (end - timedelta(days=1)).date().isoformat(), "shops": []}
    if not person or person == "all" or sid_filter == []:
        return result
    params = {"person": person}
    scope = _sid_in_clause(sid_filter, params, "sid", "top_scope")
    teams = JP_GROUPS if group_type == "jp" else PH_REPORTING_GROUPS if group_type == "ph" else None
    if teams:
        scope += " AND " + reporting_team_condition(group_type, "Marketing_Team", "sid", params, "top_team", teams)
    shops = conn.execute(text(f"""
        SELECT sid, Shop_Name, Merchandising FROM amz_shop_list
        WHERE TRIM(person_in_charge)=:person AND sid IS NOT NULL
          AND COALESCE(TRIM(Store_status), '') NOT IN ('停用','已停用','关停','授权异常') {scope}
        ORDER BY id DESC
    """), params).mappings().all()
    unique = {}
    operators = {}
    for row in shops:
        sid = str(row['sid'])
        if sid not in unique:
            unique[sid] = row['Shop_Name']
            operators[sid] = str(row.get('Merchandising') or '').strip()
    if not unique:
        return result
    query = text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, ASIN, sales7d, yesterdaySales
        FROM (
            SELECT sid, ASIN, SUM(sales) AS sales7d,
                   SUM(CASE WHEN order_time >= :yesterday THEN sales ELSE 0 END) AS yesterdaySales,
                   ROW_NUMBER() OVER (PARTITION BY sid ORDER BY SUM(sales) DESC, ASIN ASC) AS position
            FROM sale_all
            WHERE sid IN :sids AND order_time >= :start AND order_time < :end
              AND ASIN IS NOT NULL AND TRIM(ASIN) <> ''
            GROUP BY sid, ASIN HAVING SUM(sales) > 0
        ) ranked WHERE position <= 3 ORDER BY sid, position
    """).bindparams(bindparam('sids', expanding=True))
    rows = conn.execute(query, dict(sids=list(unique), start=end-timedelta(days=7),
                                   end=end, yesterday=end-timedelta(days=1))).mappings().all()
    
    totals_query = text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, SUM(sales) AS sales7d
        FROM sale_all WHERE sid IN :sids AND order_time >= :start AND order_time < :end
        GROUP BY sid
    """).bindparams(bindparam('sids', expanding=True))
    totals = {str(r['sid']): float(r['sales7d'] or 0) for r in conn.execute(
        totals_query, dict(sids=list(unique), start=end-timedelta(days=7), end=end)
    ).mappings().all()}
    products = {sid: [] for sid in unique}
    
    if rows:
        meta_params = {}
        pairs = []
        for index, row in enumerate(rows):
            meta_params[f's{index}'] = str(row['sid'])
            meta_params[f'a{index}'] = row['ASIN']
            pairs.append(f'(sid=:s{index} AND asin=:a{index})')
        metadata = conn.execute(text(f"""
            SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid, asin,
                   COALESCE(MAX(NULLIF(TRIM(local_name),'')), MAX(NULLIF(item_name,''))) AS name,
                   GROUP_CONCAT(DISTINCT NULLIF(TRIM(local_sku),'') ORDER BY local_sku SEPARATOR ' / ') AS sku,
                   MAX(marketplace) AS marketplace,
                   MAX(small_image_url) AS image
            FROM listing WHERE {' OR '.join(pairs)} GROUP BY sid, asin
        """), meta_params).mappings().all()
        lookup = {(str(r['sid']), r['asin']): r for r in metadata}
        stock_rows = conn.execute(text(f"""
            SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid, ASIN, Warehouse, MSKU, FNSKU, FBA_Available
            FROM fba WHERE {' OR '.join(pairs)}
        """), meta_params).mappings().all()
        stocks = sellable_by_product(stock_rows)
        for row in rows:
            sid = str(row['sid'])
            meta = lookup.get((sid, row['ASIN']), {})
            products[sid].append(dict(asin=row['ASIN'], name=meta.get('name') or row['ASIN'],
                sku=meta.get('sku') or '', url=product_url(meta.get('marketplace'), row['ASIN']),
                fbaAvailable=stocks.get((sid, row['ASIN'])),
                image=meta.get('image') or '', sales7d=float(row['sales7d']),
                avgDailySales=round(float(row['sales7d']) / 7, 2),
                yesterdaySales=float(row['yesterdaySales'] or 0)))
    result['shops'] = [dict(sid=sid, shop=name, products=products[sid],
                            sales7d=totals.get(sid, 0), isOwnShop=operators[sid] == person)
                       for sid, name in unique.items() if products[sid]]
    result['shops'].sort(key=lambda shop: (
        not shop['isOwnShop'], -shop['sales7d'], shop['shop'], shop['sid']))
    return result
