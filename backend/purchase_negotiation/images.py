"""Optional current product photographs for authorized procurement responses.

Reads only already-synchronized metadata, never changes frozen advice or calls ERP.
"""
import logging
from urllib.parse import urlsplit

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from erp_purchase_orders.db import get_engine

logger = logging.getLogger(__name__)


def image_url(value):
    if (not isinstance(value, str) or '\\' in value
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        return None
    value = value.strip()
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or any(c.isspace() for c in parsed.netloc)):
            return None
        parsed.port
    except ValueError:
        return None
    return value


def product_images(skus):
    skus = sorted({s for s in skus if isinstance(s, str) and s})
    if not skus:
        return {}
    if len(skus) > 800:
        raise ValueError('Product image enrichment is limited to four bounded warehouse pages')
    result = {}
    try:
        with get_engine().connect() as connection:
            connection.execute(text('SET TRANSACTION READ ONLY'))
            query = text('''SELECT /*+ MAX_EXECUTION_TIME(3000) */
                sku, pic_url FROM productList WHERE sku IN :skus
                ORDER BY id DESC LIMIT 10001''').bindparams(bindparam('skus', expanding=True))
            for start in range(0, len(skus), 100):
                batch = skus[start:start + 100]
                rows = connection.execute(query, {'skus': batch}).mappings()
                for row in rows:
                    
                    sku = row['sku']
                    if sku in batch and sku not in result:
                        result[sku] = image_url(row.get('pic_url'))
    except SQLAlchemyError as exc:
        logger.warning('event=purchase_negotiation.images.unavailable error_type=%s', type(exc).__name__)
        return {}
    return result


def with_images(response):
    """Only enrich the already-authorized, filtered page or single detail."""
    groups = response.get('groups')
    if groups is not None:
        rows = [r for g in groups for key in ('items', 'records') for r in g.get(key, [])]
        images = product_images([r['sku'] for r in rows])
        return {**response, 'groups': [{**g,
            'items': [_pictured(r, images) for r in g.get('items', [])],
            'records': [_pictured(r, images) for r in g.get('records', [])]} for g in groups]}
    if 'sku' in response:
        return _pictured(response, product_images([response['sku']]))
    rows = response.get('items')
    if rows is not None:
        images = product_images([r['sku'] for r in rows])
        return {**response, 'items': [_pictured(r, images) for r in rows]}
    item = response.get('item')
    if item:
        images = product_images([item['sku']])
        return {**response, 'item': _pictured(item, images)}
    return response


def _pictured(row, images):
    result = {**row, 'image_url': images.get(row['sku'])}
    if 'batches' in row:
        result['batches'] = [{**b, 'image_url': images.get(b.get('sku', row['sku']))} for b in row['batches']]
    return result
