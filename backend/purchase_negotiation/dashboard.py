"""首页Top与关联分析；图表和汇总均基于完整Top集合，不受列表页码影响。"""
from . import service
from .associations import links_many


def overview(query):
    data = service.report(query.model_copy(update={'scope': 'top'}), paginate=False)
    items = [item for group in data['groups'] for item in group['items']]
    associations = links_many(items)
    for item, linked in zip(items, associations):
        item['associations'] = linked
        contexts = {}
        for b in item['batches']:
            if not b['order_time'] or b['price'] is None or b['price'] <= 0:
                continue
            key = (b['is_tax'], b['tax_rate'])
            contexts.setdefault(key, []).append(b['price'])
        item['price_ranges'] = [{'is_tax': key[0], 'tax_rate': key[1], 'min': min(prices),
                                 'max': max(prices), 'count': len(prices)} for key, prices in contexts.items()]
        item['matched_exceptions'] = sum(e['kind'] == 'matched' for e in linked['exceptions'])
        item['review_exceptions'] = sum(e['kind'] == 'needs_review' for e in linked['exceptions'])
    for group in data['groups']:
        group['matched_count'] = len(group['items'])
        group['supplier_count'] = len(group['suppliers'])
        group['records'] = []
    data['notes'] = [n for n in data['notes'] if not n.startswith('默认展示全部数据')]
    data['notes'].append('首页按采购量优先展示各仓Top，图表及关联基于筛选后的完整Top集合；全部数据在独立页面查询与下载。')
    return data
