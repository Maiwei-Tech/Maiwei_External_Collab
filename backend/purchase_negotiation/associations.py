"""批量关联采购产品档案与既有异常镜像，不触发外部同步。"""
from collections import defaultdict
from datetime import datetime, timezone, timedelta

from sqlalchemy import text, bindparam, create_engine
from sqlalchemy.exc import SQLAlchemyError
from config import config


def links(item):
    return links_many([item])[0]


def links_many(items):
    from erp_purchase_orders.db import get_engine
    from database import engine
    if not items:
        return []
    skus = sorted({item['sku'] for item in items})
    products = {}
    product_available = False
    try:
        with get_engine().connect() as c:
            c.execute(text('SET TRANSACTION READ ONLY'))
            rows = c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */
                sku,category_name,product_developer,cg_price,update_time
                FROM productList WHERE sku IN :skus ORDER BY update_time DESC''')
                .bindparams(bindparam('skus', expanding=True)), {'skus': skus}).mappings().all()
            for r in rows:
                if r['sku'] in skus:
                    products.setdefault(r['sku'], dict(r))
            product_available = True
    except SQLAlchemyError:
        pass
    sources = [{'source_id': n, 'status': 'unavailable', 'synced_at': None} for n in (1, 2)]
    records = []
    usable = set()
    owned = engine is None
    try:
        if owned:
            
            
            from db_url import build_main_db_url
            engine = create_engine(build_main_db_url(config['database'], charset=False),
                                   pool_size=1, max_overflow=0, pool_pre_ping=True)
        if engine is not None:
            with engine.connect().execution_options(isolation_level='REPEATABLE READ') as c:
                with c.begin():
                    c.execute(text('SET TRANSACTION READ ONLY'))
                    c.execute(text("SET LOCAL statement_timeout='5s'"))
                    states = c.execute(text('''SELECT id,status,last_success_at,revision FROM
                        stock_check_exception_sync_state WHERE id IN (1,2) ORDER BY id''')).mappings().all()
                    records = c.execute(text('''SELECT source_id,source_row,purchase_order,sku,bad_quantity,
                        quantity_scope,quantity_status,merged_bad_quantity,quantity_range,detail,
                        handling_result,replenishment,source_url,source_snapshot_time
                        FROM stock_check_exception_records WHERE source_id IN (1,2) AND sku IN :skus
                        ORDER BY source_id,source_row''').bindparams(bindparam('skus', expanding=True)),
                        {'skus': skus}).mappings().all()
                    sources = []
                    minutes = ((config.get('stock_check') or {}).get('exception_sheet') or {}).get('stale_minutes', 15)
                    if type(minutes) is not int or minutes <= 0:
                        minutes = 15
                    for source_id in (1, 2):
                        s = next((s for s in states if s['id'] == source_id), None)
                        stamp = s['last_success_at'] if s else None
                        if stamp:
                            usable.add(source_id)
                        state = 'never' if not s or (not stamp and s['status'] == 'new') else 'unavailable' if not stamp else 'ready'
                        if stamp and stamp.tzinfo is None:
                            stamp = stamp.replace(tzinfo=timezone.utc)
                        if stamp and (s['status'] != 'ready' or datetime.now(timezone.utc)-stamp > timedelta(minutes=minutes)):
                            state = 'stale'
                        sources.append({'source_id': source_id, 'status': state, 'synced_at': stamp})
    except SQLAlchemyError:
        records = []
        usable = set()
        sources = [{'source_id': n, 'status': 'unavailable', 'synced_at': None} for n in (1, 2)]
    finally:
        if owned and engine is not None:
            engine.dispose()
    by_sku = defaultdict(list)
    for r in records:
        if r['source_id'] in usable:
            by_sku[r['sku']].append(r)
    result = []
    for item in items:
        pos = {b['order_sn'].strip().upper() for b in item['batches']}
        exceptions = [dict(r, kind='matched' if r['purchase_order'] in pos else 'needs_review')
            for r in by_sku[item['sku']] if r['purchase_order'] in pos or not r['purchase_order']]
        result.append({'product': products.get(item['sku']),
            'product_status': 'ready' if item['sku'] in products else 'not_found' if product_available else 'unavailable',
            'sources': sources, 'exceptions': exceptions})
    return result
