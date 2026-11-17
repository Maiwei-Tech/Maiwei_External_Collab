"""Read-only, batched Lingxing plan context for procurement selection.

Plan original quantities are never treated as an unpurchased balance or added to POs.
Exact SKU plans and plans explicitly referenced by that SKU's POs are associated.
Related plan original quantities are not converted into component demand.
"""
import logging
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from erp_purchase_plans.db import get_engine
from .service import GROUPS, decimal, iso

logger = logging.getLogger(__name__)
LIMIT = 10000
STATUSES = {2: '待采购', 3: '部分采购', -2: '已完成', -3: '已作废'}


def plan_references(row):
    refs = {str(row.get('plan_sn') or '').strip()} - {''}
    raw = json.loads(row.get('relation_purchase_plan_json') or '[]')
    if raw is None:
        raw = []
    if not isinstance(raw, list) or len(raw) > 100:
        raise ValueError('invalid PO plan references')
    for value in raw:
        value = value.get('plan_sn') if isinstance(value, dict) else value
        if not isinstance(value, str):
            raise ValueError('invalid PO plan identity')
        if value.strip():
            refs.add(value.strip())
    return refs


def plan_period(window, start=None, end=None, today=None):
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    if window == 'all':
        return None, today
    if window == 'history':
        if start is None or end is None or start > end or end > today or (end-start).days > 366:
            raise HTTPException(422, '请选择有效的历史采购日期范围')
        return start, end
    if window not in ('30', '90'):
        raise HTTPException(422, '无效的采购计划时间范围')
    return today-timedelta(days=int(window)-1), today


def read_rows(skus, wid, start, end, *, all_history=False):
    restriction = '' if all_history else '''AND (status IS NULL OR status <> -3)
        AND ((create_time >= :start AND create_time < :end) OR status IN (2,3))'''
    statement = text('''
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ plan_sn, sku, wid, status, status_text,
               quantity_plan, create_time, creator_real_name, supplier_name, warehouse_name, product_name
        FROM erp_purchase_plans
        WHERE sku IN :skus AND wid=:wid %s
        ORDER BY create_time DESC, plan_sn DESC LIMIT :limit
    ''' % restriction).bindparams(bindparam('skus', expanding=True))
    params = {'skus': skus, 'wid': wid, 'limit': LIMIT+1}
    if not all_history:
        params.update(start=datetime.combine(start, time.min), end=datetime.combine(end+timedelta(days=1), time.min))
    with get_engine().connect().execution_options(isolation_level='REPEATABLE READ') as c:
        with c.begin():
            c.execute(text('SET TRANSACTION READ ONLY'))
            rows = [dict(row) for row in c.execute(statement, params).mappings()]
            if len(rows) > LIMIT:
                raise ValueError('plan row limit exceeded')
            
            
            refs = defaultdict(lambda: defaultdict(set))
            source = text('''SELECT /*+ MAX_EXECUTION_TIME(8000) */
                i.sku,i.order_sn,i.plan_sn,i.relation_purchase_plan_json
                FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
                WHERE i.sku IN :skus AND i.wid=:wid AND i.is_deleted=0
                AND COALESCE(TRIM(o.status_text),'') <> '已作废'
                ORDER BY i.order_sn,i.item_id LIMIT :limit''').bindparams(bindparam('skus', expanding=True))
            purchases = list(c.execute(source, {'skus': skus, 'wid': wid, 'limit': LIMIT+1}).mappings())
            if len(purchases) > LIMIT:
                raise ValueError('PO reference lookup exceeds bounded page')
            for purchase in purchases:
                if purchase['sku'] not in skus:
                    continue
                for sn in plan_references(purchase):
                    refs[sn][purchase['sku']].add(purchase['order_sn'])
                    if len(refs) > LIMIT:
                        raise ValueError('plan reference count exceeds limit')
            if refs:
                linked = text('''SELECT /*+ MAX_EXECUTION_TIME(8000) */
                    plan_sn,sku,wid,status,status_text,quantity_plan,create_time,
                    creator_real_name,supplier_name,warehouse_name,product_name
                    FROM erp_purchase_plans WHERE plan_sn IN :plan_sns AND wid=:wid %s
                    ORDER BY create_time DESC,plan_sn DESC LIMIT :limit''' % restriction
                    ).bindparams(bindparam('plan_sns', expanding=True))
                rows += [dict(row) for row in c.execute(linked, {
                    **{k: v for k, v in params.items() if k != 'skus'}, 'plan_sns': sorted(refs)}).mappings()]
            for row in rows:
                row['_linked_orders'] = {sku: sorted(orders) for sku, orders in refs.get(row['plan_sn'], {}).items()}
            synced = c.execute(text('''SELECT last_success_end_time FROM erp_purchase_plan_sync_state
                WHERE sync_key='purchase_plans_incremental' ''')).scalar()
    if len({row['plan_sn'] for row in rows}) > LIMIT:
        raise ValueError('plan row limit exceeded')
    return rows, synced


def build(rows, skus, wid, start, end, *, all_history=False):
    result = {sku: {'records': [], 'pending_count': 0, 'pending_quantity': 0,
                   'partial_count': 0, 'partial_quantity': 0, 'recent_count': 0,
                   'recent_quantity': 0, 'completed_count': 0, 'other_count': 0,
                   'latest_created_at': None, 'void_count': 0, 'associated_count': 0} for sku in skus}
    expanded = []
    for row in rows:
        targets = ({row.get('sku')} | set(row.get('_linked_orders', {}))) & set(skus)
        expanded.extend({**row, '_target_sku': sku} for sku in sorted(targets))
    seen = {}
    for row in expanded:
        sku = row['_target_sku']
        if sku not in result or row.get('wid') != wid or (row.get('status') == -3 and not all_history):
            continue  
        sn = row.get('plan_sn')
        if not isinstance(sn, str) or not sn.strip():
            raise ValueError('plan identity missing')
        identity = (sku, sn)
        if identity in seen:
            if seen[identity] != row:
                raise ValueError('conflicting plan identity')
            continue
        seen[identity] = row
        created = row.get('create_time')
        if isinstance(created, str):
            created = datetime.fromisoformat(created)
        created_date = created.date() if isinstance(created, datetime) else None
        recent = bool(created_date and start is not None and start <= created_date <= end)
        code = row.get('status')
        if not all_history and not recent and code not in (2, 3):
            continue
        quantity = decimal(row.get('quantity_plan'))
        if quantity is not None and (quantity < 0 or quantity != quantity.to_integral_value()):
            quantity = None
        qty = int(quantity) if quantity is not None else None
        item = result[sku]
        associated = row.get('sku') != sku
        orders = row.get('_linked_orders', {}).get(sku, [])
        item['records'].append({'plan_sn': sn, 'status': code,
            'status_text': STATUSES.get(code) or str(row.get('status_text') or '未知状态'),
            'quantity': qty, 'created_at': iso(created), 'outside_window': not all_history and not recent,
            'creator': row.get('creator_real_name') or '',
            'supplier': row.get('supplier_name') or '', 'warehouse': row.get('warehouse_name') or '',
            'plan_sku': row.get('sku') or '', 'product_name': row.get('product_name') or '',
            'match_kind': 'purchase_order' if associated else 'direct',
            'associated_orders': orders[:3], 'associated_order_count': len(orders)})
        if associated:
            item['associated_count'] += 1
        if code == -3:
            item['void_count'] += 1
            continue
        def add_quantity(key):
            item[key] = item[key] + qty if not associated and item[key] is not None and qty is not None else None
        if recent:
            item['recent_count'] += 1
            add_quantity('recent_quantity')
        if code in (2, 3):
            prefix = 'pending' if code == 2 else 'partial'
            item[prefix+'_count'] += 1
            add_quantity(prefix+'_quantity')
        elif code == -2:
            item['completed_count'] += 1
        else:
            item['other_count'] += 1
    for item in result.values():
        item['records'].sort(key=lambda r: (r['created_at'] or '', r['plan_sn']), reverse=True)
        item['total'] = len(item['records'])
        item['valid_total'] = item['total'] - item['void_count']
        item['latest_created_at'] = item['records'][0]['created_at'] if item['records'] else None
    return result


def report(skus, group, window='30', start=None, end=None, *, today=None):
    wid = next((g['wid'] for g in GROUPS if g['key'] == group), None)
    if wid is None:
        raise HTTPException(422, '采购计划须指定具体仓库')
    if not skus or len(skus) > 50 or any(not isinstance(s, str) or not s.strip() or len(s) > 160 for s in skus):
        raise HTTPException(422, '请指定1至50个有效SKU')
    start, end = plan_period(window, start, end, today)
    try:
        history = window == 'all'
        rows, synced = read_rows(list(dict.fromkeys(skus)), wid, start, end, **({'all_history': True} if history else {}))
        items = build(rows, skus, wid, start, end, all_history=history)
        now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
        if not isinstance(synced, datetime) or synced > now+timedelta(minutes=1):
            raise ValueError('plan sync watermark unavailable')
        return {'items': items, 'start': start.isoformat() if start else None, 'end': end.isoformat(), 'history': history,
                'synced_at': iso(synced), 'stale': now-synced > timedelta(minutes=90), 'group': group}
    except Exception as exc:
        logger.warning('event=negotiation.plans.unavailable error_type=%s', type(exc).__name__)
        raise HTTPException(503, '采购计划暂未读取完整，历史量价仍可查看，请重试') from None
