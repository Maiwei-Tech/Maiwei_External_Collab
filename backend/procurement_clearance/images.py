"""Optional SKU photographs, fetched once per authorized page, never per row."""
import logging
from urllib.parse import urlsplit
from sqlalchemy import text, bindparam
from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger(__name__)


def product_images(skus):
    from erp_purchase_orders.db import get_engine
    skus = sorted({s for s in skus if s})
    if not skus:
        return {}
    result = {}
    try:
        with get_engine().connect() as conn:
            conn.execute(text('SET TRANSACTION READ ONLY'))
            query = text('SELECT /*+ MAX_EXECUTION_TIME(3000) */ sku, pic_url FROM productList '
                         'WHERE sku IN :skus ORDER BY id DESC LIMIT 10001').bindparams(bindparam('skus', expanding=True))
            for start in range(0, len(skus), 100):
                batch = skus[start:start+100]
                for row in conn.execute(query, {'skus': batch}).mappings():
                    sku = row['sku']
                    if sku not in batch or sku in result:
                        continue
                    url = str(row.get('pic_url') or '').strip()
                    parsed = urlsplit(url)
                    result[sku] = url if (parsed.scheme in {'http', 'https'} and parsed.hostname
                        and not parsed.username and not parsed.password and '\\' not in url
                        and not any(ord(c) < 32 for c in url)) else None
    except (SQLAlchemyError, ValueError):
        log.warning('event=clearance.product_images.unavailable')
        return {}
    return result


def enrich(data):
    rows = data.get('items', []) if 'items' in data else [data] if 'sku' in data else []
    images = product_images([r.get('sku') or r.get('SKU') for r in rows])
    for row in rows:
        row['imageUrl'] = images.get(row.get('sku') or row.get('SKU'))
    return data
