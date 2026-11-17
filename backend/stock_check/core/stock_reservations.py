"""加工在途预留：同步库找名单、领星核量；只附提示，不修改库存原值。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import logging

from stock_check.timing import observe

CST = timezone(timedelta(hours=8))
MAX_CANDIDATES = 600
MAX_RECENT = 600
MAX_ORDER_ROWS = 3000
logger = logging.getLogger(__name__)
REVIEW_NOTE = '预留尚未核全，请核对后填写。'


def _quantity(value):
    if value is None or isinstance(value, bool):
        raise ValueError('missing processing quantity')
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('invalid processing quantity') from None
    if not number.is_finite() or number < 0 or number > 1e15 or number != number.to_integral_value():
        raise ValueError('invalid processing quantity')
    return int(number)


def _references(value, key, *, allow_empty=False):
    values = json.loads(value) if isinstance(value, str) else value
    if not isinstance(values, list):
        raise ValueError('invalid processing references')
    result = []
    for one in values:
        name = one.get(key) if isinstance(one, dict) else one
        if allow_empty and isinstance(name, str) and not name.strip():
            continue
        if not isinstance(name, str) or not name.strip():
            raise ValueError('invalid processing reference')
        result.append(name.strip())
    return list(dict.fromkeys(result))


def _stamp(value):
    value = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(value, datetime):
        raise ValueError('missing processing watermark')
    return value.replace(tzinfo=CST) if value.tzinfo is None else value.astimezone(CST)


def _field(checked_at, *, status='review', quantity=None, note=REVIEW_NOTE, details=None):
    return {'status': status, 'quantity': quantity, 'reference_quantity': None,
            'checked_at': checked_at, 'note': note, 'details': details or []}


def _targets(items):
    result = defaultdict(list)
    for item in items:
        wids = tuple(str(wid) for wid in item.get('warehouse_ids') or [item.get('wid')])
        for stock in [item, *(item.get('parts') or [])]:
            
            if stock.get('transit', 0) > 0:
                result[stock['sku']].append((stock, wids))
    return result


def _mirror(data, skus):
    rows = data._rows('''
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ p.ptp_sn, i.sku
        FROM process_plan p JOIN process_plan_item i ON i.ptp_id = p.ptp_id
        WHERE i.sku IN :skus AND (i.quantity_pre_lock > 0 OR p.status IN (1, 2))
        GROUP BY p.ptp_sn, i.sku
        ORDER BY CASE WHEN MAX(i.quantity_pre_lock) > 0 THEN 0 ELSE 1 END, p.ptp_sn DESC
        LIMIT :limit''', skus=list(skus), limit=MAX_CANDIDATES + 1)
    if len(rows) > MAX_CANDIDATES:
        raise ValueError('processing candidate limit')
    candidates = defaultdict(set)
    for row in rows:
        name, sku = row.get('ptp_sn'), row.get('sku')
        if not isinstance(name, str) or not name.strip() or sku not in skus:
            raise ValueError('invalid processing candidate')
        candidates[name.strip()].add(sku)
    return candidates


def _recent_start(data, now):
    rows = data._rows('''
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ 'plans' AS source, MIN(sync_time) AS synced_at FROM process_plan
        UNION ALL SELECT 'items' AS source, MIN(sync_time) AS synced_at FROM process_plan_item''')
    times = {row['source']: _stamp(row.get('synced_at')) for row in rows}
    if set(times) != {'plans', 'items'}:
        raise ValueError('incomplete processing watermark')
    first = min(times.values())
    if any(stamp > now + timedelta(minutes=1) for stamp in times.values()) or now - first > timedelta(days=2):
        raise ValueError('stale processing watermark')
    return first.date().isoformat()


def _live(lingxing, data, candidates, now):
    plans, failed = {}, False
    
    names = list(candidates)
    for start in range(0, len(names), 100):
        wanted = set(names[start:start + 100])
        try:
            with observe('processing_reservations', 'known', plans=len(wanted)):
                values = lingxing.processing_plans(ptp_sns=sorted(wanted), max_records=MAX_CANDIDATES)
            found = {plan['ptp_sn']: plan for plan in values if plan.get('ptp_sn') in wanted}
            failed |= set(found) != wanted
            plans.update(found)
        except Exception as error:
            logger.warning('event=stock_check.reservations.known_unavailable error_type=%s', type(error).__name__)
            failed = True
    try:
        first = _recent_start(data, now)
        with observe('processing_reservations', 'recent') as metric:
            values = lingxing.processing_plans(created_from=first,
                created_to=(now.date() + timedelta(days=1)).isoformat(), max_records=MAX_RECENT)
            metric['plans'] = len(values)
        
        plans.update((plan['ptp_sn'], plan) for plan in values)
    except Exception as error:
        logger.warning('event=stock_check.reservations.recent_unavailable error_type=%s', type(error).__name__)
        failed = True
    
    
    return list(plans.values()), failed


def _entries(plans, targets, warehouses, candidates):
    entries, invalid = [], set()
    for plan in plans:
        warehouse = str(plan.get('warehouse_name') or '').strip()
        matching_wids = [str(wid) for wid, name in warehouses.items() if name == warehouse]
        wid = matching_wids[0] if len(matching_wids) == 1 else None
        if wid is not None and not any(wid in wids for occurrences in targets.values() for _, wids in occurrences):
            continue
        parts = plan.get('items')
        if not isinstance(parts, list):
            invalid.update(candidates.get(plan.get('ptp_sn'), ()))
            continue
        seen = set()
        for part in parts:
            sku = part.get('sku') if isinstance(part, dict) else None
            if sku not in targets:
                continue
            if wid is not None and not any(wid in wids for _, wids in targets[sku]):
                continue
            if sku in seen:
                invalid.add(sku)
                continue
            seen.add(sku)
            try:
                quantity = _quantity(part.get('quantity_pre_lock'))
                status = _quantity(plan.get('status'))
                if status not in (1, 2, 3, 4) or status in (3, 4) and quantity:
                    raise ValueError('invalid processing state')
                if not quantity:
                    continue
                if wid is None:
                    invalid.add(sku)
                    continue
                orders = _references(part.get('purchase_order_sn'), 'order_sn')
                entries.append({'sku': sku, 'wid': wid, 'pp': plan.get('purchase_plan_sn'),
                    'ptp_sn': plan['ptp_sn'], 'combo_sku': str(plan.get('sku') or ''),
                    'purchase_orders': orders, 'warehouse': warehouse, 'quantity': quantity})
            except (ValueError, TypeError, KeyError):
                invalid.add(sku)
    return entries, invalid


def _unverified_candidates(candidates, plans, targets, warehouses):
    """旧候选无法逐件核回时才提示；已确认释放/零预留不保留行级标签。"""
    found = {plan['ptp_sn']: plan for plan in plans}
    unknown = set()
    for name, skus in candidates.items():
        plan = found.get(name) or {}
        matching_wids = [str(wid) for wid, value in warehouses.items() if value == plan.get('warehouse_name')]
        wid = matching_wids[0] if len(matching_wids) == 1 else None
        parts = plan.get('items')
        for sku in skus:
            if wid is not None and not any(wid in wids for _, wids in targets[sku]):
                continue
            matches = [part for part in parts or [] if isinstance(part, dict) and part.get('sku') == sku]
            try:
                if len(matches) != 1:
                    raise ValueError('missing processing candidate')
                _quantity(matches[0].get('quantity_pre_lock'))
            except (ValueError, TypeError):
                unknown.add(sku)
    return unknown


def _order_rows(data, entries):
    orders = sorted({po for entry in entries for po in entry['purchase_orders']})
    if not orders:
        return []
    rows = data._rows('''
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ i.order_sn, i.sku, i.sid, i.wid, i.item_id,
               i.plan_sn, i.relation_purchase_plan_json, i.quantity_receive
        FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.order_sn IN :orders AND i.sku IN :skus AND i.is_deleted = 0
          AND COALESCE(i.source_is_delete, 0) = 0 AND o.status NOT IN (-1, 122, 124) LIMIT :limit''',
        orders=orders, skus=sorted({entry['sku'] for entry in entries}), limit=MAX_ORDER_ROWS + 1)
    if len(rows) > MAX_ORDER_ROWS:
        raise ValueError('processing purchase row limit')
    return rows


def _match(entry, rows):
    """只有单 PO、单来源明细才确认；API 没有逐 PO 分摊量，不能按比例猜。"""
    if entry['wid'] is None or len(entry['purchase_orders']) != 1 or not entry['pp']:
        return None
    matched = []
    for row in rows:
        if (row.get('sku') != entry['sku'] or str(row.get('wid')) != entry['wid']
                or row.get('order_sn') != entry['purchase_orders'][0]):
            continue
        if entry['pp'] != row.get('plan_sn'):
            references = _references(row.get('relation_purchase_plan_json') or [], 'plan_sn', allow_empty=True)
            if entry['pp'] not in references:
                continue
        matched.append(row)
    return matched[0] if len(matched) == 1 else None


def attach_processing_reservations(items, lingxing, data, *, store_sids=(), store_names=None,
                                   warehouse_names=None, now=None):
    """给门户字典回包附加预留提示；上传入口可直接复用，不改变计划量/库存量。"""
    now = (now or datetime.now(CST)).astimezone(CST)
    checked_at = now.isoformat(timespec='seconds')
    targets = _targets(items)
    if not targets:
        return {'status': 'ready', 'checked_at': checked_at, 'note': ''}
    metadata = {'status': 'review', 'checked_at': checked_at, 'note': REVIEW_NOTE}
    store_names = store_names or {}
    scope = {'0', *map(str, store_sids)}
    fields = {sku: _field(checked_at) for sku in targets}
    annotated = set()
    candidates = {}
    try:
        if data is None or not callable(getattr(lingxing, 'processing_plans', None)):
            raise ValueError('processing source unavailable')
        with observe('processing_reservations', 'snapshot', skus=len(targets)):
            candidates = _mirror(data, targets)
            plans, failed = _live(lingxing, data, candidates, now)
            entries, invalid = _entries(plans, targets, warehouse_names or {}, candidates)
            rows = _order_rows(data, entries)
            annotated.update(_unverified_candidates(candidates, plans, targets, warehouse_names or {}))
            annotated.update(invalid)
        confirmed, allocations = defaultdict(int), defaultdict(list)
        for entry in entries:
            sku = entry['sku']
            detail = {key: entry[key] for key in ('ptp_sn', 'combo_sku', 'purchase_orders', 'warehouse', 'quantity')}
            detail.update(source='来源待核对', verified=False)
            try:
                match = _match(entry, rows)
                if match is not None:
                    raw_sid = match.get('sid')
                    sid = str(raw_sid).strip() if raw_sid is not None else ''
                    if sid and sid not in scope:
                        continue
                    if sid:
                        detail['source'] = '公共库存' if sid == '0' else store_names.get(sid, '所选店铺')
                    
                    if sid and _quantity(match.get('quantity_receive')) >= entry['quantity']:
                        detail['verified'] = True
                        allocations[(match.get('order_sn'), match.get('item_id'), sku)].append(
                            (detail, _quantity(match.get('quantity_receive'))))
            except (ValueError, TypeError):
                invalid.add(sku)
            fields[sku]['details'].append(detail)
            annotated.add(sku)
        for (_, _, sku), group in allocations.items():
            if sum(detail['quantity'] for detail, _ in group) > min(balance for _, balance in group):
                for detail, _ in group:
                    detail['verified'] = False
            else:
                confirmed[sku] += sum(detail['quantity'] for detail, _ in group)
        for sku, quantity in confirmed.items():
            fields[sku]['quantity'] = quantity
        if failed or invalid:
            metadata['note'] = REVIEW_NOTE
    except Exception as error:
        logger.warning('event=stock_check.reservations.unavailable error_type=%s', type(error).__name__)
        metadata.update(status='unavailable', note='加工预留暂未查到，请核对后填写。')
        fields = {sku: _field(checked_at, status='unavailable', note=metadata['note']) for sku in targets}
        
        annotated.update(sku for skus in candidates.values() for sku in skus)
    for sku, occurrences in targets.items():
        if sku not in annotated:
            continue
        for stock, wids in occurrences:
            field = dict(fields[sku], details=[dict(detail) for detail in fields[sku]['details']])
            
            if len({other_wids for _, other_wids in occurrences}) > 1:
                field.update(quantity=None, details=[], note='同一商品跨仓预留需分别核对后填写。')
            stock['processing_reservation'] = field
    for item in items:
        marked_parts = [part for part in item.get('parts') or [] if part.get('processing_reservation')]
        affected = [part['sku'] for part in marked_parts if
                    any(detail['quantity'] > 0 for detail in part['processing_reservation']['details'])]
        if marked_parts:
            item['processing_reservation'] = dict(item.get('processing_reservation') or _field(checked_at),
                                                 status='review', reference_quantity=None)
            if affected:
                item['processing_reservation']['affected_parts'] = list(dict.fromkeys(affected))
    return metadata
