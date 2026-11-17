"""组合采购只认本款 PP→PTP→PO 的物料归属；不从公共子件池反推成品。"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import logging

from stock_check.core.stock_query import Breakdown
from stock_check.core.stock_reservations import _quantity, _references
from stock_check.core.stock_trace import SHIPPING, SIGNED, NON_PARCEL_NUMBERS

logger = logging.getLogger(__name__)
MAX_PLANS = 2000
MAX_ROWS = 20_000
COMPLETED_PURCHASE_ORDER = 9
CST = timezone(timedelta(hours=8))
REVIEW = '组合采购归属未核全，保留成品现货；齐货和未齐货数量待核对。'


class ComboSupplyReview(ValueError):
    def __init__(self, reason, note):
        super().__init__(reason)
        self.note = note


def _own_detail(item):
    """去掉旧计算可能合入的子件明细，只留下直接采购整套。"""
    detail = deepcopy(item.breakdown) if item.breakdown is not None else Breakdown()
    parts = [part.breakdown.scaled(part.per_set) if part.breakdown else Breakdown() for part in item.parts]
    if parts and all(part.same_as(parts[0]) for part in parts[1:]):
        for name in ('signed', 'shipping', 'not_shipped', 'unknown', 'other'):
            setattr(detail, name, max(0, getattr(detail, name) - getattr(parts[0], name)))
    return detail


def _rows(data, plans):
    roots = sorted({plan['purchase_plan_sn'] for plan in plans})
    orders = sorted({number for plan in plans for part in plan.get('items') or []
                     for number in _references(part.get('purchase_order_sn') or [], 'order_sn')})
    pp = data._rows('''SELECT /*+ MAX_EXECUTION_TIME(8000) */ plan_sn, sku, sid, wid, quantity_plan, status
        FROM erp_purchase_plans WHERE plan_sn IN :plans LIMIT :limit''', plans=roots, limit=MAX_ROWS + 1) if roots else []
    po = data._rows('''SELECT /*+ MAX_EXECUTION_TIME(8000) */ i.order_sn, i.sku, i.sid, i.wid,
        i.item_id, i.plan_sn, i.relation_purchase_plan_json, i.quantity_receive,
        o.status AS order_status,
        EXISTS (SELECT 1 FROM erp_purchase_order_logistics l WHERE l.order_sn = i.order_sn
                AND l.is_deleted = 0 AND NULLIF(TRIM(l.logistics_order_no), '') IS NOT NULL
                AND TRIM(l.logistics_order_no) NOT IN :non_parcels) AS has_logistics
        FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.order_sn IN :orders AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
          AND o.status NOT IN (-1, 122, 124)
        LIMIT :limit''', orders=orders, non_parcels=NON_PARCEL_NUMBERS, limit=MAX_ROWS + 1) if orders else []
    if len(pp) > MAX_ROWS or len(po) > MAX_ROWS or len({row['plan_sn'] for row in pp}) != len(pp):
        raise ValueError('incomplete combo purchase sources')
    return {row['plan_sn']: row for row in pp}, po


def _purchase_part(plan, part, rows, wid, sids):
    numbers = _references(part.get('purchase_order_sn') or [], 'order_sn')
    matched = []
    for row in rows:
        if row['order_sn'] not in numbers or row['sku'] != part['sku'] or str(row['wid']) != wid:
            continue
        references = _references(row.get('relation_purchase_plan_json') or [], 'plan_sn', allow_empty=True)
        if plan['purchase_plan_sn'] not in [row.get('plan_sn'), *references]:
            continue
        if row.get('sid') is None or str(row['sid']) not in sids:
            raise ValueError('combo material outside seller scope')
        matched.append(row)
    if len({row['item_id'] for row in matched}) != len(matched):
        raise ValueError('duplicate combo material row')
    
    if len(numbers) != 1 or len(matched) != 1:
        raise ComboSupplyReview('ambiguous combo material purchase',
            '加工计划 %s 的子件 %s 无法唯一对应有效采购明细。关联采购单 %s，请核对作废状态及采购关联。' %
            (plan['ptp_sn'], part['sku'], '、'.join(numbers) or '未记录'))
    return matched[0]


def _plan_supply(plan, item, root, rows, wid, sids, budgets, allocations, conflicts):
    recipe = {part.sku: part.per_set for part in item.parts}
    parts = plan.get('items')
    if not isinstance(parts, list) or len(parts) != len(recipe) or {p.get('sku') for p in parts} != set(recipe):
        present = {part.get('sku') for part in parts} if isinstance(parts, list) else set()
        missing = '、'.join(sku for sku in recipe if sku not in present)
        raise ComboSupplyReview('processing recipe mismatch',
            '加工计划 %s 的子件与当前组合配方不一致。%s请核对该加工计划。' %
            (plan['ptp_sn'], '缺少子件 %s。' % missing if missing else '子件或用量不一致。'))
    quantity = _quantity(plan.get('group_quantity_process_plan'))
    processed = _quantity(plan.get('group_quantity_processed'))
    processing = _quantity(plan.get('group_quantity_processing'))
    remaining = quantity - processed
    if remaining < 0 or processing > remaining:
        raise ValueError('invalid processing progress')
    ready_base = _quantity(plan.get('group_quantity_process_available'))
    if ready_base + processing > remaining:
        raise ValueError('invalid processing availability')
    available_parts, possible_parts, notes, unverified = [], [], [], []
    for part in parts:
        sku = part['sku']
        rate = _quantity(part.get('group_rate_count'))
        if rate != recipe[sku]:
            raise ValueError('processing ratio mismatch')
        incoming = _quantity(part.get('quantity_pre_lock'))
        locked = (_quantity(part.get('quantity_available_lock_purchase')) +
                  _quantity(part.get('quantity_available_lock_storage')))
        if incoming + locked > remaining * rate:
            raise ValueError('processing material exceeds remaining quantity')
        signed = possible = 0
        state = '库存锁定'
        numbers = _references(part.get('purchase_order_sn') or [], 'order_sn')
        if incoming:
            row = _purchase_part(plan, part, rows, wid, sids)
            purchase_balance = row.get('quantity_receive')
            if row.get('order_status') == COMPLETED_PURCHASE_ORDER and purchase_balance == 0:
                
                state = '采购单已结案，待到货 0 件'
            else:
                key = (row['order_sn'], row['item_id'])
                allocations[key].add(item.sku)
                budgets[key] += incoming
                if budgets[key] > _quantity(purchase_balance):
                    conflicts.add(key)
                    raise ComboSupplyReview('processing allocations exceed purchase balance',
                        '采购单 %s 的子件 %s 被加工计划预留 %d 件，超过当前待到货 %d 件，请核对来源分配。' %
                        (row['order_sn'], sku, budgets[key], _quantity(purchase_balance)))
                stock = next(stock for stock in item.parts if stock.sku == sku)
                states = {one['status'] for one in (stock.breakdown.shipments if stock.breakdown else [])
                          if one['order_sn'] == row['order_sn']}
                
                if states == {SIGNED}:
                    signed = possible = incoming
                    state = '已核签收'
                elif states == {SHIPPING}:
                    state = '已发货未签收'
                elif row.get('has_logistics'):
                    possible = incoming
                    state = '物流签收数量待核'
                    unverified.append('%s 的采购单 %s：%s。' % (sku, row['order_sn'], state))
                else:
                    state = '未发货'
        available_parts.append((locked + signed) // rate)
        possible_parts.append((locked + possible) // rate)
        notes.append('%s：%s；本计划预留 %d 件；%s' % (sku, '、'.join(numbers) or '库存锁定', incoming, state))
    ready = min(remaining - processing, min(available_parts))
    possible = min(remaining - processing, min(possible_parts))
    if ready < ready_base or ready != possible:
        raise ComboSupplyReview('processing availability contradicts materials',
            '加工计划 %s 的齐货数量待核对。%s' %
            (plan['ptp_sn'], ''.join(unverified) or '签收、锁定资料与领星可加工量不一致，请核对该计划。'))
    return {'ptp_sn': plan['ptp_sn'], 'purchase_plan_sn': root['plan_sn'], 'warehouse': plan['warehouse_name'],
            'pending_quantity': remaining, 'ready_quantity': ready, 'processing_quantity': processing,
            'incomplete_quantity': remaining - processing - ready, 'notes': notes}


def attach_combo_supply(items, lingxing, data, *, store_sids=(), store_names=None, warehouse_names=None, selected_wids=()):
    combos = {sku: item for sku, item in items.items() if item.combo}
    if not combos:
        return
    checked_at = datetime.now(CST).isoformat(timespec='seconds')
    sids = {'0', *map(str, store_sids)}
    stores = set((store_names or {}).values())
    names = warehouse_names or {}
    own, own_known = {}, {}
    for sku, item in combos.items():
        own_known[sku] = not item.own_transit or item.breakdown is not None
        own[sku] = _own_detail(item)
        item.available, item.transit = item.own_available, item.own_transit
        item.breakdown = own[sku]
        item.combo_supply = dict(status='review', checked_at=checked_at, pending_quantity=None,
                                finished_quantity=item.own_available,
                                ready_quantity=None, processing_quantity=None, incomplete_quantity=None,
                                available_signed=None, signed_quantity=None, note=REVIEW, plans=[])
    try:
        if data is None or not callable(getattr(lingxing, 'processing_plans', None)):
            raise ValueError('combo allocation source unavailable')
        plans = []
        for start in range(0, len(combos), 100):
            wanted = list(combos)[start:start + 100]
            page = lingxing.processing_plans(skus=wanted, max_records=MAX_PLANS)
            if len(page) > MAX_PLANS or any(plan.get('sku') not in wanted for plan in page):
                raise ValueError('processing filter incomplete')
            plans.extend(page)
        if len({plan['ptp_sn'] for plan in plans}) != len(plans):
            raise ValueError('duplicate processing plan')
        if any(_quantity(plan.get('status')) not in (1, 2, 3, 4) for plan in plans):
            raise ValueError('unknown processing plan state')
        active = [plan for plan in plans if _quantity(plan.get('status')) in (1, 2)]
        roots, rows = _rows(data, active)
    except Exception as error:
        logger.warning('event=stock_check.combo_supply.unavailable error_type=%s', type(error).__name__)
        return
    grouped = defaultdict(list)
    for plan in active:
        grouped[plan['sku']].append(plan)
    
    budgets, allocations, conflicts = defaultdict(int), defaultdict(set), set()
    failures, review_notes = set(), {}
    for sku, item in combos.items():
        supply = item.combo_supply
        scoped = []
        try:
            for plan in grouped[sku]:
                root = roots.get(plan.get('purchase_plan_sn'))
                if root is None or root.get('sku') != sku or root.get('sid') is None or root.get('wid') is None:
                    raise ValueError('missing combo purchase root')
                wid = str(root['wid'])
                allowed = set(map(str, selected_wids or [item.wid]))
                if str(root['sid']) not in sids or wid not in allowed:
                    continue
                owner = plan.get('seller_name')
                if not isinstance(owner, str):
                    raise ValueError('missing processing owner')
                if owner.strip() and owner.strip() not in stores:
                    if str(root['sid']) == '0':
                        continue
                    raise ValueError('processing owner disagrees with purchase scope')
                if str(root.get('status')) in ('-3', '122', '124'):
                    raise ValueError('cancelled combo purchase root')
                if names.get(wid) != plan.get('warehouse_name'):
                    raise ValueError('processing warehouse mismatch')
                scoped.append(_plan_supply(plan, item, root, rows, wid, sids, budgets, allocations, conflicts))
            by_root = defaultdict(int)
            for plan in scoped:
                by_root[plan['purchase_plan_sn']] += _quantity(next(
                    value['group_quantity_process_plan'] for value in grouped[sku] if value['ptp_sn'] == plan['ptp_sn']))
            for plan in plans:
                if (plan['sku'] == sku and _quantity(plan['status']) == 3
                        and plan.get('purchase_plan_sn') in by_root):
                    by_root[plan['purchase_plan_sn']] += _quantity(plan.get('group_quantity_processed'))
            if any(qty > _quantity(roots[sn].get('quantity_plan')) for sn, qty in by_root.items()):
                raise ValueError('processing plans exceed purchase plan')
            quantities = {key: sum(plan[key] for plan in scoped) for key in
                          ('pending_quantity', 'ready_quantity', 'processing_quantity', 'incomplete_quantity')}
            own_signed = own[sku].signed
            supply.update(quantities, status='ready', note='仅统计本款采购和加工计划；子件行仍为该 SKU 总量。',
                          plans=scoped, available_signed=item.own_available + own_signed + quantities['ready_quantity'] if own_known[sku] else None,
                          signed_quantity=own_signed + quantities['ready_quantity'] if own_known[sku] else None)
            item.transit += quantities['pending_quantity']
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            failures.add(sku)
            review_notes[sku] = error.note if isinstance(error, ComboSupplyReview) else REVIEW
            logger.warning('event=stock_check.combo_supply.review error_type=%s', type(error).__name__)
    if failures:
        related = {sku for key in conflicts for sku in allocations[key]}
        
        for sku in combos:
            if sku in failures or sku in related:
                item = combos[sku]
                item.transit = item.own_transit
                orders = sorted({key[0] for key in conflicts if sku in allocations[key]})
                note = review_notes.get(sku) or '共用采购单 %s 的加工预留超过待到货余量，请核对来源分配。' % '、'.join(orders)
                item.combo_supply.update(status='review', pending_quantity=None, ready_quantity=None,
                    processing_quantity=None, incomplete_quantity=None, available_signed=None,
                    signed_quantity=None, plans=[], note=note)
