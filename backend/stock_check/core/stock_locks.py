"""锁定总量来自库存快照；未发货单仅追溯用途，绝不再次扣库存。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import logging

from stock_check.core.stock_reservations import _quantity
from stock_check.core.stock_lingxing import _num

logger = logging.getLogger(__name__)
NOTE = '锁定量已从现货可用中排除，不再扣减；下列为关联未发货单，单据数量仅供追溯，锁定还可能包含加工、调拨等用途。'
REVIEW = '发货单归属尚未核全，可能还有加工、调拨等锁定；现货和锁定总量保留。'


def _sources(line, order):
    raw = line.get('warehouse_items') or []
    if not isinstance(raw, list) or any(not isinstance(row, dict) for row in raw):
        raise ValueError('invalid shipment warehouse sources')
    warehouses = [row for row in raw if str(row.get('wid', 0)).isdigit()
                  and int(row['wid']) > 0]
    for row in warehouses or [line]:
        owner = row.get('seller_id')
        
        if owner is None:
            continue
        owner = '0' if owner == '' else str(owner)
        wid = str(row.get('wid') or line.get('wid') or order.get('wid'))
        fnsku = str(row.get('warehouse_fnsku') or row.get('fnsku') or line.get('fnsku') or '')
        yield (wid, owner, fnsku), row, len(warehouses) > 1


def attach_stock_locks(items, lingxing, *, inventory_rows, store_sids=()):
    """同SKU只查一次；用实际仓、库存归属和FNSKU过滤，公共量不按目标店再过滤。"""
    targets, contexts = defaultdict(list), defaultdict(set)
    checked_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    for item in items:
        wids = tuple(str(wid) for wid in item.get('warehouse_ids') or [item['wid']])
        for stock in [item, *item.get('parts', [])]:
            if stock.get('locked', 0) > 0:
                targets[stock['sku']].append((stock, wids))
                stock['stock_lock'] = dict(status='review', checked_at=checked_at, note=REVIEW, details=[])
    if not targets:
        return
    owners = {'0', *map(str, store_sids)}
    for row in inventory_rows:
        sku = row.get('sku')
        if sku in targets and str(row.get('seller_id')) in owners and _num(row.get('product_lock_num')) > 0:
            contexts[sku].add((str(row['wid']), str(row['seller_id']), str(row.get('fnsku') or '')))
    try:
        orders = lingxing.shipment_orders(sorted(targets), max_records=600)
    except Exception as error:
        logger.warning('event=stock_check.locks.unavailable error_type=%s', type(error).__name__)
        for occurrences in targets.values():
            for stock, _ in occurrences:
                stock['stock_lock'].update(status='unavailable', note='发货单明细暂未查到；现货和锁定总量保留，请重新查询核对。')
        return
    details, invalid = defaultdict(list), set()
    for order in orders:
        if not isinstance(order, dict):
            invalid.update(targets)
            continue
        if str(order.get('status')) not in ('-1', '0') or str(order.get('is_delete', 0)) != '0':
            continue
        lines, seen = order.get('items'), set()
        if not isinstance(lines, list):
            invalid.update(targets)
            continue
        for line in lines:
            if not isinstance(line, dict):
                invalid.update(targets)
                continue
            sku = line.get('sku')
            if sku not in targets or str(line.get('is_delete', 0)) != '0':
                continue
            try:
                key = (order['shipment_sn'], line['id'])
                if key in seen:
                    raise ValueError('duplicate shipment line')
                seen.add(key)
                quantity = _quantity(line.get('num'))
                store = line.get('sname')
                if not isinstance(store, str) or not store.strip():
                    raise ValueError('missing destination store')
                for source, row, split in _sources(line, order):
                    if source not in contexts[sku]:
                        continue
                    wid, owner, _ = source
                    entry = dict(shipment_sn=order['shipment_sn'], store=store.strip(), status=int(order['status']),
                        status_name='待发货' if str(order['status']) == '0' else '待配货',
                        warehouse=str(row.get('wname') or line.get('wname') or order.get('wname') or wid),
                        source='公共库存' if owner == '0' else str(row.get('seller_name') or '店铺 ' + owner),
                        quantity=None if split else quantity)
                    details[(sku, wid)].append(entry)
            except (ValueError, TypeError, KeyError) as error:
                invalid.add(sku)
                logger.warning('event=stock_check.locks.review error_type=%s', type(error).__name__)
    for sku, occurrences in targets.items():
        for stock, wids in occurrences:
            rows = [entry for wid in wids for entry in details[(sku, wid)]]
            
            ready = bool(rows) and sku not in invalid
            stock['stock_lock'].update(status='ready' if ready else 'review',
                                      note=NOTE if ready else REVIEW, details=rows)
