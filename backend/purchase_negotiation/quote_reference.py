"""Read synchronized product quote references; never contact suppliers or mutate ERP."""
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from erp_purchase_orders.db import get_engine
from .images import image_url
from .service import decimal, iso

logger = logging.getLogger(__name__)


def read_products(skus):
    with get_engine().connect() as c:
        c.execute(text('SET TRANSACTION READ ONLY'))
        rows = list(c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(4000) */
            sku,supplier_quote,updated_at FROM productList WHERE sku IN :skus
            ORDER BY id DESC LIMIT 5001''').bindparams(bindparam('skus', expanding=True)), {'skus': skus}).mappings())
    if len(rows) > 5000:
        raise ValueError('quote source row limit exceeded')
    result = {}
    for row in rows:
        if row['sku'] in skus and row['sku'] not in result:
            result[row['sku']] = dict(row)
    return result


def array(value):
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else []


def number(value):
    if isinstance(value, bool):
        return None
    value = decimal(value)
    return float(value) if value is not None and value >= 0 else None


def clean_link(value):
    if not isinstance(value, str) or len(value) > 4096:
        return None
    value = value.strip()
    
    if '://' not in value and (value.startswith('detail.1688.com/') or value.startswith('www.1688.com/')):
        value = 'https://' + value
    return image_url(value)


def price(value):
    result = number(value)
    return result if result is not None and result > 0 else None


def parse_supplier(s):
    if not isinstance(s, dict):
        raise ValueError('invalid supplier quote')
    identity = s.get('supplier_id', s.get('supplierId'))
    if isinstance(identity, bool):
        identity = None
    links = s.get('supplier_product_url') or s.get('supplierProductUrl') or []
    if isinstance(links, str): links = [links]
    links = list(dict.fromkeys(v for v in (clean_link(x) for x in array(links)) if v))
    quotes = array(s.get('quotes') or s.get('quoteList'))
    if len(quotes) > 50 or len(links) > 30:
        raise ValueError('quote reference limit exceeded')
    values = []
    for q in quotes:
        if not isinstance(q, dict): raise ValueError('invalid quote conditions')
        steps = array(q.get('step_prices') or q.get('stepPrices'))
        if len(steps) > 100: raise ValueError('quote steps limit exceeded')
        tax = q.get('is_tax')
        values.append({'currency': str(q.get('currency') or '').strip() or None,
            'is_tax': int(tax) if str(tax) in ('0', '1') else None,
            'tax_rate': number(q.get('tax_rate')), 'steps': [
                {'moq': number(p.get('moq')), 'price': price(p.get('price')),
                 'price_with_tax': price(p.get('price_with_tax'))} for p in steps if isinstance(p, dict)]})
    return {'supplier_id': str(identity) if identity not in (None, '', 0, '0') else None,
        'supplier_name': str(s.get('supplier_name') or s.get('supplierName') or '未提供名称')[:250],
        'links': links, 'quotes': values, 'delivery_days': number(s.get('quote_cg_delivery')),
        'remark': str(s.get('quote_remark') or s.get('remark') or '')[:1000]}


def references(products):
    captured = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
    try:
        source = read_products(sorted({p.sku for p in products}))
    except (SQLAlchemyError, ValueError) as error:
        logger.warning('event=negotiation.quotes.unavailable error_type=%s', type(error).__name__)
        source = None
    result = []
    for p in products:
        record = source.get(p.sku) if source is not None else None
        item = {'sku': p.sku, 'supplier_id': p.supplier_id, 'currency': p.currency,
                'status': 'unavailable' if source is None else 'missing', 'supplier': None,
                'other_suppliers': [], 'product_updated_at': iso(record.get('updated_at')) if record else None,
                'captured_at': captured}
        if record:
            try:
                raw = record.get('supplier_quote')
                if isinstance(raw, str):
                    if len(raw) > 1_000_000: raise ValueError('quote source size exceeded')
                    raw = json.loads(raw) if raw.strip() else []
                if isinstance(raw, dict):
                    raw = next((raw[k] for k in ('data','items','list','records','supplier_quotes') if isinstance(raw.get(k), list)), [raw])
                if raw is not None and not isinstance(raw, list): raise ValueError('invalid quote payload')
                suppliers = array(raw)
                if len(suppliers) > 100: raise ValueError('supplier quote limit exceeded')
                suppliers = [parse_supplier(s) for s in suppliers]
                matched = [s for s in suppliers if s['supplier_id'] == str(p.supplier_id)]
                if len(matched) > 1: raise ValueError('duplicate supplier quote identity')
                item.update(status='ready', supplier=matched[0] if matched else None,
                            other_suppliers=[s for s in suppliers if s['supplier_id'] != str(p.supplier_id)])
            except (ValueError, TypeError):
                item['status'] = 'unavailable'
        result.append(item)
    return result


def preparation(product, body, reference):
    return {'inquiry_quantity': body.inquiry_quantity, 'target_price': body.target_price,
            'currency': product.currency, 'quote_reference': {**reference, 'other_suppliers': []},
            'note': '询价数量与目标价为采购本人拟定，不是下单承诺；档案报价不是本轮新报价'}
