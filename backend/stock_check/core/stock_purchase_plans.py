"""可选采购计划快照：只读待采购 PP，转单关联不猜剩余量，不参与库存计算。"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import logging

from stock_check.timing import observe

CST = timezone(timedelta(hours=8))
MAX_PLANS = 50_000
MAX_LINKS = 50_000
STALE_AFTER = timedelta(minutes=90)
logger = logging.getLogger(__name__)


def _quantity(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return int(number) if number.is_finite() and 0 <= number <= 1e15 and number == number.to_integral_value() else None


def _scope_id(value):
    value = str(value if value is not None else '').strip()
    return '0' if value in ('', '0') else value


def _stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('purchase plan sync timestamp unavailable')
    return value.replace(tzinfo=CST) if value.tzinfo is None else value.astimezone(CST)


@dataclass
class PurchasePlanSnapshot:
    plans: list = field(default_factory=list)
    linked: set = field(default_factory=set)
    status: str = 'ready'
    synced_at: str = None

    def __post_init__(self):
        self.by_sku = defaultdict(list)
        for plan in self.plans:
            self.by_sku[plan['sku']].append(plan)

    def metadata(self):
        return {'enabled': True, 'synced_at': self.synced_at, 'status': self.status}

    def matching(self, sku, wids):
        wids = set(map(str, wids))
        return [plan for plan in self.by_sku.get(sku, []) if plan.get('wid') is None or str(plan['wid']) in wids]

    def candidate(self, sku, wids):
        return any(_quantity(plan.get('quantity_plan')) != 0 for plan in self.matching(sku, wids))

    def fields(self, sku, wids):
        if self.status == 'unavailable':
            return {'purchase_plan_quantity': None, 'purchase_plan_status': 'unavailable',
                    'purchase_plan_note': '采购计划数据未读取完整，请稍后重新查询。'}
        plans = self.matching(sku, wids)
        quantities = [_quantity(plan.get('quantity_plan')) for plan in plans]
        transferred = any(plan['plan_sn'] in self.linked for plan in plans)
        if transferred or any(qty is None for qty in quantities):
            return {'purchase_plan_quantity': None, 'purchase_plan_status': 'review',
                    'purchase_plan_note': ('存在已关联采购单的待采购计划，未转单余额待核；未重复计入计划原量。'
                                           if transferred else '采购计划数量不完整，需核对原计划。')}
        return {'purchase_plan_quantity': sum(quantities), 'purchase_plan_status': 'ready',
                'purchase_plan_note': ''}

    def attach(self, items, *, selected_wids=None):
        for item in items:
            wids = selected_wids or item.get('warehouse_ids') or [item['wid']]
            item.update(self.fields(item['sku'], wids))
            
            for part in item.get('parts') or []:
                part.update(self.fields(part['sku'], wids))


def disabled_metadata():
    return {'enabled': False, 'synced_at': None, 'status': 'ready'}


def read_purchase_plans(data, sids, wids, *, skus=None, now=None):
    """同一范围只读一次 PP；公共及 NULL 仓计划由 plan_sn 去重，不按店相加。"""
    if data is None:
        return PurchasePlanSnapshot(status='unavailable')
    now = now or datetime.now(CST)
    selected = {_scope_id(sid) for sid in sids} | {'0'}
    warehouses = set(map(str, wids))
    try:
        with observe('purchase_plans', 'snapshot') as metric:
            states = data._rows('''
                SELECT /*+ MAX_EXECUTION_TIME(8000) */ 'plans' AS source, last_success_end_time FROM erp_purchase_plan_sync_state
                WHERE sync_key = 'purchase_plans_incremental'
                UNION ALL
                SELECT 'orders' AS source, last_success_end_time FROM erp_purchase_order_sync_state
                WHERE sync_key = 'purchase_orders_incremental' ''')
            times = {row['source']: _stamp(row.get('last_success_end_time')) for row in states}
            if set(times) != {'plans', 'orders'} or any(value > now + timedelta(minutes=1) for value in times.values()):
                raise ValueError('purchase plan sync watermark incomplete')
            synced = min(times.values())
            params = {'sids': [int(sid) for sid in selected if sid != '0'],
                      'wids': [int(wid) for wid in warehouses], 'limit': MAX_PLANS + 1}
            scope = '(p.sid IS NULL OR p.sid = 0' + (' OR p.sid IN :sids)' if params['sids'] else ')')
            if not params['sids']:
                params.pop('sids')
            sku_filter = ''
            if skus is not None:
                if not skus:
                    return PurchasePlanSnapshot(status='stale' if now - synced > STALE_AFTER else 'ready',
                                                synced_at=synced.isoformat(timespec='seconds'))
                sku_filter = ' AND p.sku IN :skus'
                params['skus'] = list(dict.fromkeys(skus))
            rows = data._rows('''
                SELECT /*+ MAX_EXECUTION_TIME(8000) */ p.plan_sn, p.sku, p.sid, p.wid, p.quantity_plan
                FROM erp_purchase_plans p WHERE p.status = 2 AND %s
                  AND (p.wid IN :wids OR p.wid IS NULL) %s LIMIT :limit''' % (scope, sku_filter), **params)
            if len(rows) > MAX_PLANS:
                raise ValueError('purchase plan row limit exceeded')
            plans = {}
            for row in rows:
                
                if _scope_id(row.get('sid')) not in selected or (row.get('wid') is not None and str(row['wid']) not in warehouses):
                    continue
                if not isinstance(row.get('plan_sn'), str) or not row['plan_sn'].strip() or not isinstance(row.get('sku'), str) or not row['sku'].strip():
                    raise ValueError('purchase plan identity incomplete')
                row = dict(row, plan_sn=row['plan_sn'].strip(), sku=row['sku'].strip())
                old = plans.get(row['plan_sn'])
                if old is not None and old != row:
                    raise ValueError('conflicting duplicate purchase plan')
                plans[row['plan_sn']] = row
            linked = set()
            names = list(plans)
            if names:
                
                
                records = data._rows('''
                    SELECT /*+ MAX_EXECUTION_TIME(8000) */ i.plan_sn, i.relation_purchase_plan_json
                    FROM erp_purchase_order_items i
                    LEFT JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
                    WHERE i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
                      AND (o.status IS NULL OR o.status NOT IN (-1, 122, 124))
                      AND (i.plan_sn IN :plan_sns
                        OR JSON_OVERLAPS(i.relation_purchase_plan_json, :references)
                        OR JSON_OVERLAPS(JSON_EXTRACT(i.relation_purchase_plan_json, '$[*].plan_sn'), :references))
                    LIMIT :limit''', plan_sns=names, references=json.dumps(names), limit=MAX_LINKS + 1)
                if len(records) > MAX_LINKS:
                    raise ValueError('purchase plan order links incomplete')
                for row in records:
                    references = json.loads(row.get('relation_purchase_plan_json') or '[]')
                    if references is None:
                        references = []
                    if not isinstance(references, list):
                        raise ValueError('purchase plan order references invalid')
                    references = [value.get('plan_sn') if isinstance(value, dict) else value for value in references]
                    references.append(row.get('plan_sn'))
                    linked.update(value.strip() for value in references
                                  if isinstance(value, str) and value.strip() in plans)
            metric.update(plans=len(plans), linked_plans=len(linked))
            return PurchasePlanSnapshot(list(plans.values()), linked,
                                        'stale' if now - synced > STALE_AFTER else 'ready',
                                        synced.isoformat(timespec='seconds'))
    except Exception as error:
        logger.warning('event=stock_check.purchase_plans.unavailable error_type=%s', type(error).__name__)
        return PurchasePlanSnapshot(status='unavailable')
