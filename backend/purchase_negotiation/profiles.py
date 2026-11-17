"""Minimal personnel context for an already-authorized procurement page.

Clearance-matched contact, developer and the last PO operator are different roles.
Names here grant no access to another employee's records or work queues.
"""
import logging

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from erp_purchase_orders.db import get_engine
from .service import GROUPS, iso

logger = logging.getLogger(__name__)


def read_profiles(skus, order_sns):
    products, operators = {}, {}
    with get_engine().connect() as c:
        c.execute(text('SET TRANSACTION READ ONLY'))
        statement = text('''SELECT /*+ MAX_EXECUTION_TIME(3000) */
            sku, product_developer, updated_at FROM productList
            WHERE sku IN :skus ORDER BY id DESC LIMIT 10001''').bindparams(bindparam('skus', expanding=True))
        for offset in range(0, len(skus), 100):
            batch = skus[offset:offset+100]
            rows = list(c.execute(statement, {'skus': batch}).mappings())
            if len(rows) > 10000:
                raise ValueError('product profile row limit exceeded')
            for row in rows:
                if row['sku'] in batch and row['sku'] not in products:
                    products[row['sku']] = dict(row)
        if order_sns:
            statement = text('''SELECT /*+ MAX_EXECUTION_TIME(3000) */ order_sn, opt_realname
                FROM erp_purchase_orders WHERE order_sn IN :orders
                  AND COALESCE(TRIM(status_text),'') <> '已作废'
                LIMIT 801''').bindparams(bindparam('orders', expanding=True))
            operators = {r['order_sn']: r['opt_realname'] for r in c.execute(statement, {'orders': order_sns}).mappings()}
    return products, operators


def read_responsibilities(skus):
    
    
    from procurement_clearance.source import resolve_identities
    return resolve_identities(skus, cached_only=True, include_parents=False)


def responsibility(info, warehouse):
    from procurement_clearance.owner_routing import FIXED
    lookup = info.get('planLookup', {})
    routing = info.get('ownerRouting', {}).get(warehouse, {})
    available = bool(routing) and (warehouse in FIXED or (
        lookup.get('status') == 'succeeded' and lookup.get('historyComplete') is True))
    names = routing.get('resolvedOwners', []) if available else []
    reason = routing.get('ownerRoutingError') if available else '负责人匹配依据暂未完整读取'
    return {
        'status': 'ready' if names and not reason else 'unmatched' if available else 'unavailable',
        'names': names if not reason else [],
        'group': routing.get('resolvedGroup') if available else None,
        'basis': routing.get('ownerRoutingBasis') if available else None,
        'reason': reason or (None if names else '未匹配到负责人，请核对'),
        'rule_version': routing.get('ownerRoutingVersion') if available else None,
        'source': '采购清仓管理负责人匹配规则',
        'queried_at': lookup.get('queriedAt') if available else None,
    }


def with_profiles(response):
    items = [item for group in response.get('groups', []) for item in group.get('items', [])]
    skus = sorted({r['sku'] for r in items if r.get('sku')})
    if not skus:
        return response
    if len(skus) > 800:
        raise ValueError('product profile enrichment exceeds page limit')
    def latest_order(item):
        return next((b['order_sn'] for b in item.get('batches', []) if b.get('order_time')), '')
    order_sns = sorted({latest_order(r) for r in items} - {''})
    try:
        products, operators = read_profiles(skus, order_sns)
        state = 'ready'
    except (SQLAlchemyError, ValueError) as error:
        logger.warning('event=negotiation.product_profiles.unavailable error_type=%s', type(error).__name__)
        products, operators, state = {}, {}, 'unavailable'
    try:
        responsibilities = read_responsibilities(skus)
    except Exception as error:
        
        logger.warning('event=negotiation.product_responsibilities.unavailable error_type=%s', type(error).__name__)
        responsibilities = {}
    warehouses = {g['key']: g['warehouse'] for g in GROUPS}
    def attach(item, group):
        p = products.get(item['sku'], {})
        return {**item, 'product_profile': {
            'status': state, 'matched': item['sku'] in products,
            'developer': str(p.get('product_developer') or '').strip() or None,
            'responsibility': responsibility(responsibilities.get(item['sku'].casefold(), {}), warehouses.get(group['key'])),
            'recent_buyer': str(operators.get(latest_order(item)) or '').strip() or None,
            'recent_order_sn': latest_order(item) or None, 'updated_at': iso(p.get('updated_at')),
            'source': '领星产品档案；最近经办来自当前窗口内最近一张采购单'}}
    return {**response, 'groups': [{**g, 'items': [attach(r, g) for r in g.get('items', [])]} for g in response['groups']]}


def with_task_profiles(tasks):
    """Enrich authorized, paged tasks without rewriting their frozen evidence.

    Contact routing uses the task's warehouse, not the list's current filter.
    The PO operator belongs to the saved selection period, not a new trade.
    """
    if not tasks:
        return []
    groups = [{'key': task['group_key'], 'items': [{
        'sku': task['sku'], 'batches': task['snapshot'].get('batches', [])}]} for task in tasks]
    enriched = with_profiles({'groups': groups})['groups']
    return [{**task, 'product_profile': group['items'][0]['product_profile']}
            for task, group in zip(tasks, enriched, strict=True)]
