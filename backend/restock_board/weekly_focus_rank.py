"""Exact-ASIN, exact-marketplace public Catalog ranks; never infer from children."""
from collections import OrderedDict
from datetime import datetime
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

from listing.services import sp_api_client

_cache = OrderedDict()
_lock = Lock()


def parse_catalog_ranks(payload, *, asin, marketplace_id, as_of):
    items = [item for item in payload.get('items', []) if item.get('asin') == asin]
    if len(items) != 1:
        return dict(ranks=[], asOf=as_of, source='amazon_catalog', reason='目录未返回唯一目标ASIN')
    blocks = [block for block in items[0].get('salesRanks', [])
              if block.get('marketplaceId') == marketplace_id]
    ranks = []
    for block in blocks:
        for field, kind in [('displayGroupRanks', '大类'), ('classificationRanks', '子类')]:
            for row in block.get(field, []):
                rank = row.get('rank')
                title = str(row.get('title') or '').strip()
                if isinstance(rank, int) and not isinstance(rank, bool) and rank > 0 and title:
                    value = dict(value=rank, category=title, kind=kind)
                    if value not in ranks:
                        ranks.append(value)
    return dict(ranks=ranks, asOf=as_of, source='amazon_catalog',
                reason='' if ranks else 'Amazon目录未提供该ASIN在当前站点的排名')


def fetch_catalog_ranks(*, sid, asin, auth):
    key = (sid, auth['marketplace_id'], asin)
    with _lock:
        cached = _cache.get(key)
        if cached and monotonic() - cached[0] < 3600:
            _cache.move_to_end(key)
            return cached[1]
    payload = sp_api_client.search_catalog_items(refresh_token=auth['refresh_token'],
        marketplace_id=auth['marketplace_id'], region=auth.get('region'),
        identifiers=asin, identifiers_type='ASIN', included_data='salesRanks', page_size=1)
    result = parse_catalog_ranks(payload, asin=asin, marketplace_id=auth['marketplace_id'],
        as_of=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    with _lock:
        _cache[key] = (monotonic(), result)
        _cache.move_to_end(key)
        while len(_cache) > 256:
            _cache.popitem(last=False)
    return result
