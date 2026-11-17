"""Read-only search-term evidence; overlapping report windows are never summed."""
import re
from collections import defaultdict
from sqlalchemy import text
from restock_board.sp_storage import sp_mapping_table

from .market_keywords import load_keywords


def summarize(rows):
    periods = {str(r['time']) for r in rows if re.fullmatch(r'\d{4}-\d{2}-\d{2}~\d{4}-\d{2}-\d{2}', str(r['time']))}
    if not periods:
        return {'period': None, 'terms': []}
    period = max(periods, key=lambda p: (p.split('~')[1], p.split('~')[0]))
    
    latest = {}
    for r in rows:
        if str(r['time']) != period:
            continue
        key = tuple(str(r.get(k) or '') for k in ('campaign_id', 'ad_group_id', 'customer_search_term', 'keyword_id', 'target_id', 'expanded_target_id', 'match_type'))
        if key not in latest or str(r.get('updated_at') or '') > str(latest[key].get('updated_at') or ''):
            latest[key] = r
    terms = defaultdict(lambda: dict(clicks=0, orders=0, cost=0., sales=0., impressions=0))
    for r in latest.values():
        word = str(r.get('customer_search_term') or '').strip()
        if not word:
            continue
        for k in terms[word]:
            terms[word][k] += float(r.get(k) or 0)
    result = []
    for word, values in terms.items():
        cost, sales, clicks, orders = (values[k] for k in ('cost', 'sales', 'clicks', 'orders'))
        result.append(dict(term=word, **values, acos=cost / sales * 100 if sales else None,
                           cvr=orders / clicks * 100 if clicks else None,
                           cpc=cost / clicks if clicks else None,
                           category='有出单' if orders > 0 else '花费无单' if cost > 0 else '待观察'))
    return {'period': period, 'terms': sorted(result, key=lambda r: (-r['orders'], -r['sales'], -r['clicks']))}


def load_insights(conn, shop, asin, sku):
    from .ad_target_checks import cached_check
    rows = conn.execute(text(f"""
        SELECT r.* FROM sp_search_term_report r
        WHERE r.shop_name=:shop AND EXISTS (
          SELECT 1 FROM {sp_mapping_table()} p WHERE p.shop_name=r.shop_name
            AND p.entity_level='商品广告' AND p.asin_info=:asin AND p.sku=:sku
            AND p.campaign_id=r.campaign_id AND p.ad_group_id=r.ad_group_id)
        ORDER BY r.time DESC, r.updated_at DESC LIMIT 10001
    """), dict(shop=shop, asin=asin, sku=sku)).mappings().all()
    report = summarize(rows) if len(rows) <= 10000 else {'period': None, 'terms': []}
    report['note'] = ('搜索词数据超过读取上限，暂不排名' if len(rows) > 10000 else
        '采用最近一个完整报表区间；搜索词属于关联广告组，可能包含同组其他商品，不能直接归因给当前SKU。花费无单不等于差词，需结合相关性、点击样本及目标CPA判断。')
    market = load_keywords(conn, asin, shop=shop)
    report['market'] = {**market, 'date': market['snapshotDate'],
                        'keywords': market['keywords'][:30]}
    report['targetCheck'] = cached_check(shop, asin, sku)
    return report
