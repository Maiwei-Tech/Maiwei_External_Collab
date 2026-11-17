"""本店与公共库存、组合品套数、采购物流的只读计算。"""

from stock_check.timing import observe, timed

from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json

from sqlalchemy.exc import SQLAlchemyError

from stock_check.core.stock_lingxing import (COMMON_SELLER, _num, inventory_rows_for,
                                           inventory_sources_for, seller_scope, stock_for)
from stock_check.core.stock_trace import SHIPPING, SIGNED, UNAVAILABLE, carrier_name, parcel_number

OPEN_ORDER = '待到货'      
OPEN_PLAN = '待采购'       


UNPLACED_ORDERS = ('待提交', '待下单')

PRODUCT_DETAILS_MAX_AGE = timedelta(hours=30)


def _version_number(value):
    """源同步版本只比较已维护的正数；空版本由镜像有效期约束。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number > 0 else None


def _synced_at(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('invalid sync time')
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else
            value.astimezone(timezone.utc))


def _json_value(value):
    return json.loads(value) if isinstance(value, (str, bytes, bytearray)) else value


@dataclass
class Breakdown:
    """See the collaboration README for environment and data scope."""
    signed: int = 0          
    signed_at: str = ''      
    shipping: int = 0        
    not_shipped: int = 0     
    unknown: int = 0         
    other: int = 0           
    planned: int = 0         
    
    
    
    
    shipments: list = field(default_factory=list)

    def scaled(self, per_set):
        return Breakdown(self.signed // per_set, self.signed_at, self.shipping // per_set,
                         self.not_shipped // per_set, self.unknown // per_set, self.other // per_set,
                         self.planned // per_set)

    def same_as(self, other):
        return (self.signed, self.shipping, self.not_shipped, self.unknown, self.other, self.planned) == (
            other.signed, other.shipping, other.not_shipped, other.unknown, other.other, other.planned)


@dataclass
class PartStock:
    sku: str
    per_set: int
    available: int = 0
    transit: int = 0
    known: bool = False
    breakdown: Breakdown = None
    inventory_sources: list = None  
    locked: int = None              


@dataclass
class ItemStock:
    sku: str
    wid: str
    available: int = 0       
    transit: int = 0
    known: bool = False      
    locked: int = 0          
    parts: list = field(default_factory=list)   
    own_available: int = 0   
    own_transit: int = 0
    breakdown: Breakdown = None
    inventory_sources: list = None  
    combo_supply: dict = None       

    @property
    def combo(self):
        return bool(self.parts)

    @property
    def uneven(self):
        """子件不齐：各子件能凑的套数不一样，或在途明细折成套数后不一样。"""
        if not self.parts:
            return False
        now = {p.available // p.per_set for p in self.parts}
        later = {(p.available + p.transit) // p.per_set for p in self.parts}
        if len(now) > 1 or len(later) > 1:
            return True
        details = [p.breakdown.scaled(p.per_set) for p in self.parts if p.breakdown is not None]
        return any(not d.same_as(details[0]) for d in details[1:])

    def to_dict(self, *, include_sources=False):
        data = asdict(self)
        for part in data['parts']:
            if part['locked'] is None or not include_sources:
                part.pop('locked', None)
        if self.combo_supply is None:
            data.pop('combo_supply', None)
        if not include_sources:
            data.pop('inventory_sources', None)
            for part in data['parts']:
                part.pop('inventory_sources', None)
        data.update(combo=self.combo, uneven=self.uneven)
        return data


def available_with_signed(item):
    """可用＋已签收未入库；组合品合并子件后取瓶颈套数，未知明细不冒充零。"""
    supply = getattr(item, 'combo_supply', None)
    if supply is not None:
        return supply['available_signed']
    parts = getattr(item, 'parts', None)
    if not parts:
        if item.transit and item.breakdown is None:
            return None
        return item.available + (item.breakdown.signed if item.breakdown else 0)
    totals = [available_with_signed(part) for part in parts]
    if any(total is None for total in totals) or (item.own_transit and item.breakdown is None):
        return None
    details = [part.breakdown.scaled(part.per_set) if part.breakdown else Breakdown() for part in parts]
    child_signed = details[0].signed if all(d.same_as(details[0]) for d in details[1:]) else 0
    own_signed = (item.breakdown.signed if item.breakdown else 0) - child_signed
    return item.own_available + own_signed + min(total // part.per_set for total, part in zip(totals, parts))


def signed_quantity(item):
    """纯已签收未入库：普通品按件，组合品按签收子件瓶颈＋已组装整套。"""
    supply = getattr(item, 'combo_supply', None)
    if supply is not None:
        return supply['signed_quantity']
    parts = getattr(item, 'parts', None)
    if not parts:
        if item.transit and item.breakdown is None:
            return None
        return item.breakdown.signed if item.breakdown else 0
    quantities = [signed_quantity(part) for part in parts]
    if any(quantity is None for quantity in quantities) or (item.own_transit and item.breakdown is None):
        return None
    details = [part.breakdown.scaled(part.per_set) if part.breakdown else Breakdown() for part in parts]
    
    merged_child_signed = details[0].signed if all(d.same_as(details[0]) for d in details[1:]) else 0
    own_signed = (item.breakdown.signed if item.breakdown else 0) - merged_child_signed
    return own_signed + min(quantity // part.per_set for quantity, part in zip(quantities, parts))




class PurchaseData:
    """只读：productList、未到货采购单（含快递）、待采购计划。``engine`` 是 SQLAlchemy 引擎（mwkj 库）。"""

    def __init__(self, engine):
        self.engine = engine

    @timed('purchase')
    def _rows(self, sql, **params):
        from sqlalchemy import bindparam, text
        statement = text(sql)
        for name, value in params.items():
            if isinstance(value, (list, tuple, set)):
                statement = statement.bindparams(bindparam(name, expanding=True))
        
        normalized = ' '.join(sql.lower().split())
        label = ('inventory_candidates' if 'from cangku' in normalized else
                 'listing_candidates' if 'from listing' in normalized else
                 'product_details' if 'from erp_product_info' in normalized else
                 'product_versions' if 'select id, sku, is_combo, update_time' in normalized else
                 'combo_flags' if 'select sku, is_combo' in normalized else
                 'product_names' if 'from productlist' in normalized else
                 'purchase_candidates' if 'limit :limit' in normalized else
                 'open_plans' if 'union all' in normalized else 'open_orders')
        with ExitStack() as stack:
            with observe('db_connect', label):
                conn = stack.enter_context(self.engine.connect())
            with observe('db_execute', label):
                result = conn.execute(statement, params)
            with observe('db_fetch', label) as metric:
                rows = [dict(row) for row in result.mappings()]
                metric['rows'] = len(rows)
                return rows

    def combo_flags(self, skus):
        """{sku: True/False}；productList 里没有的 SKU 不在结果里。"""
        if not skus:
            return {}
        rows = self._rows('SELECT sku, is_combo FROM productList WHERE sku IN :skus ORDER BY id DESC', skus=list(skus))
        flags = {}
        for row in rows:
            flags.setdefault(str(row['sku']), str(row['is_combo']) == '1')
        return flags

    def product_details(self, skus):
        """完整配方镜像与失效 SKU；缺表或不可读时保留原产品接口路径。"""
        from erp_product_info.payload import normalize_product

        wanted = list(dict.fromkeys(skus))
        wanted_set = set(wanted)
        products, invalid = {}, set()
        if not wanted:
            return products, invalid
        with observe('product_details', 'database', requested_skus=len(wanted)) as metric:
            rows, versions = [], {}
            try:
                for start in range(0, len(wanted), 1000):
                    rows.extend(self._rows('''
                        SELECT sku, product_id, is_combo, combo_product_list, raw_json,
                               source_product_row_id, source_product_update_time, synced_at
                        FROM erp_product_info WHERE sku IN :skus''', skus=wanted[start:start + 1000]))
                found = [row['sku'] for row in rows if row.get('sku') in wanted_set]
                for start in range(0, len(found), 1000):
                    latest = self._rows('''
                        SELECT id, sku, is_combo, update_time FROM productList
                        WHERE sku IN :skus ORDER BY id DESC''', skus=found[start:start + 1000])
                    for row in latest:
                        versions.setdefault(str(row['sku']), row)
            except SQLAlchemyError:
                metric.update(hits=0, misses=len(wanted), unavailable=1)
                return products, invalid

            now = datetime.now(timezone.utc)
            for row in rows:
                sku = row.get('sku')
                if sku not in wanted_set:
                    continue
                try:
                    age = now - _synced_at(row.get('synced_at'))
                    if age < timedelta(0) or age > PRODUCT_DETAILS_MAX_AGE:
                        raise ValueError('stale product details')
                    raw = _json_value(row.get('raw_json'))
                    if not isinstance(raw, dict) or raw.get('sku') != sku:
                        raise ValueError('product identity mismatch')
                    product = normalize_product(raw, sku)
                    envelope = normalize_product(dict(sku=sku, id=row.get('product_id'), is_combo=row.get('is_combo'),
                        combo_product_list=_json_value(row.get('combo_product_list'))), sku)
                    if (product['id'] != envelope['id'] or product['is_combo'] != envelope['is_combo'] or
                            product['combo_product_list'] != envelope['combo_product_list']):
                        raise ValueError('product details mismatch')
                    latest = versions.get(sku)
                    source_id = _version_number(row.get('source_product_row_id'))
                    if source_id is None or source_id != source_id.to_integral_value():
                        raise ValueError('invalid product source version')
                    if latest is not None:
                        if str(latest.get('is_combo')) != str(product['is_combo']):
                            raise ValueError('product flag mismatch')
                        latest_id = _version_number(latest.get('id'))
                        source_time = _version_number(row.get('source_product_update_time'))
                        latest_time = _version_number(latest.get('update_time'))
                        if ((source_id is not None and latest_id is not None and source_id != latest_id)
                                or (source_time is not None and latest_time is not None
                                    and source_time < latest_time)):
                            raise ValueError('outdated product version')
                    products[sku] = dict(raw, **product)
                except (ValueError, TypeError, KeyError):
                    invalid.add(sku)
            metric.update(hits=len(products), misses=len(wanted) - len(products), invalid=len(invalid))
        return products, invalid

    def open_orders(self, skus, wid):
        """未到货采购单：每行一个（SKU、采购单、快递单号），没快递单号的 number 是 None。"""
        if not skus:
            return []
        multi = isinstance(wid, (list, tuple))
        warehouse_filter = 'i.wid IN :wids' if multi else 'i.wid = :wid'
        warehouses = {'wids': list(dict.fromkeys(map(int, wid)))} if multi else {'wid': int(wid)}
        return self._rows('''
            SELECT i.sku, i.order_sn, i.sid, i.quantity_receive AS qty, i.item_id,
                   l.logistics_company AS company, NULLIF(TRIM(l.logistics_order_no), '') AS number
            FROM erp_purchase_order_items i
            JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
            LEFT JOIN erp_purchase_order_logistics l ON l.order_sn = i.order_sn AND l.is_deleted = 0
            WHERE i.sku IN :skus AND %s AND i.is_deleted = 0 AND IFNULL(i.quantity_receive, 0) > 0
              AND o.status_text = :status''' % warehouse_filter, skus=list(skus), status=OPEN_ORDER, **warehouses)

    def open_plans(self, skus, wid):
        """采购未下单：待采购的计划，加上建了还没下的采购单。"""
        if not skus:
            return []
        multi = isinstance(wid, (list, tuple))
        plan_filter = 'wid IN :wids' if multi else 'wid = :wid'
        item_filter = 'i.wid IN :wids' if multi else 'i.wid = :wid'
        warehouses = {'wids': list(dict.fromkeys(map(int, wid)))} if multi else {'wid': int(wid)}
        return self._rows('''
            SELECT sku, sid, quantity_plan AS qty FROM erp_purchase_plans
            WHERE sku IN :skus AND status_text = :status AND (%s OR wid IS NULL)
            UNION ALL
            SELECT i.sku, i.sid, i.quantity_receive AS qty
            FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
            WHERE i.sku IN :skus AND %s AND i.is_deleted = 0 AND IFNULL(i.quantity_receive, 0) > 0
              AND o.status_text IN :unplaced''' % (plan_filter, item_filter), skus=list(skus), status=OPEN_PLAN,
                          unplaced=list(UNPLACED_ORDERS), **warehouses)


def _ours(sid, store_sid):
    """采购单/计划是分给本店的，或没分店铺（公共）。"""
    sid = str(sid if sid is not None else '').strip()
    return sid in ('', COMMON_SELLER) or sid in seller_scope(store_sid)


SHIPMENT_ORDER = {SIGNED: 0, SHIPPING: 1}


def _shipment(order_sn, order, number, company, found):
    return {'order_sn': order_sn, 'qty': order['qty'], 'parcels': len(order['numbers']), 'number': number,
            'company': company or carrier_name(found.get('carrier')), 'status': found['status'],
            'signed_at': found.get('signed_at') or '', 'detail': found.get('detail') or '',
            'events': found.get('events') or [], 'carrier': found.get('carrier') or '',
            'queried_at': found.get('queried_at') or ''}


def breakdowns(data, tracer, skus, wid, store_sid, transit):
    """{sku: Breakdown}；``transit`` 是领星的待到货（用来算对不上的「其他」）。"""
    orders = defaultdict(lambda: {'qty': 0, 'items': set(), 'numbers': {}})
    for row in data.open_orders(skus, wid):
        if not _ours(row.get('sid'), store_sid):
            continue
        order = orders[(row['sku'], row['order_sn'])]
        if row.get('item_id') not in order['items']:          
            order['items'].add(row.get('item_id'))
            order['qty'] += _num(row.get('qty'))
        number = parcel_number(row.get('number'))
        if number:
            order['numbers'][number] = row.get('company') or ''
    result = {sku: Breakdown() for sku in skus}
    for (sku, order_sn), order in orders.items():
        detail = result[sku]
        if not order['numbers']:
            detail.not_shipped += order['qty']
            continue
        found = [tracer.lookup(number, company) if tracer
                 else {'status': UNAVAILABLE, 'signed_at': None, 'detail': ''}
                 for number, company in order['numbers'].items()]
        detail.shipments += [_shipment(order_sn, order, number, company, one)
                             for (number, company), one in zip(order['numbers'].items(), found)]
        states = [(one['status'], one['signed_at'], one['detail']) for one in found]
        if all(state == SIGNED for state, _, _ in states):
            detail.signed += order['qty']
            last = max((at or '' for _, at, _ in states), default='')   
            if last and (not detail.signed_at or last < detail.signed_at):
                detail.signed_at = last
        elif any(state == SHIPPING for state, _, _ in states):
            detail.shipping += order['qty']
        else:
            detail.unknown += order['qty']
    for row in data.open_plans(skus, wid):
        if _ours(row.get('sid'), store_sid) and row['sku'] in result:
            result[row['sku']].planned += _num(row.get('qty'))
    for sku, detail in result.items():
        counted = detail.signed + detail.shipping + detail.not_shipped + detail.unknown
        detail.other = max(0, transit.get(sku, 0) - counted)
        detail.shipments.sort(key=lambda s: SHIPMENT_ORDER.get(s['status'], 2))   
    return result




def combo_recipes(lingxing, data, skus, unknown):
    """{组合品 SKU: [(子件, 每套几个)]}。productList 标了组合品的，和它里面没有、领星库存也查不到的，才问领星产品资料。"""
    prepared = getattr(lingxing, 'combo_recipes', None)
    if callable(prepared):
        return prepared(skus)
    flags = data.combo_flags(skus) if data is not None else {}
    recipes = {}
    for sku in skus:
        if flags.get(sku) or (sku not in flags and sku in unknown):
            parts = lingxing.combo_parts(sku)
            if parts:
                recipes[sku] = parts
    return recipes


def query(lingxing, skus, *, wid_for, store_sid=None, planned=None, data=None, tracer=None, detail='short',
          include_sources=False):
    """一批 SKU（去重保序）→ {sku: ItemStock}。

    ``wid_for(sku)`` 定仓库；``planned`` 是 {sku: 计划数}，``detail='short'`` 时只给可用不够计划的查在途明细，
    'all' 全查，'transit' 只拆有待到货的主品/子件，'none' 不碰采购单和物流。
    ``data`` 为空时不识别组合品、不查明细。
    ``include_sources`` 仅门户最终快照开启；候选筛选不创建每店归属，避免放大内存。
    计划数是 None（门户批量查询里没填数量的行）当成「不知道够不够」，也查明细。
    """
    skus = list(dict.fromkeys(skus))
    planned = planned or {}
    items = {sku: ItemStock(sku, str(wid_for(sku))) for sku in skus}
    by_wid = defaultdict(list)
    for sku in skus:
        by_wid[items[sku].wid].append(sku)

    for wid, wanted in by_wid.items():
        rows = inventory_rows_for(lingxing, wid, wanted)
        sources = inventory_sources_for(rows, wid, store_sid, wanted) if include_sources else {}
        for sku, stock in stock_for(rows, wid, store_sid, wanted).items():
            item = items[sku]
            item.available = item.own_available = stock.available
            item.transit = item.own_transit = stock.transit
            item.known = stock.known
            item.locked = stock.locked
            item.inventory_sources = sources.get(sku)

    unknown = {sku for sku in skus if not items[sku].known}
    recipes = combo_recipes(lingxing, data, skus, unknown) if data is not None else {}
    for sku, parts in recipes.items():
        item = items[sku]
        children = [child for child, _ in parts]
        rows = inventory_rows_for(lingxing, item.wid, children)
        child_stock = stock_for(rows, item.wid, store_sid, children)
        child_sources = inventory_sources_for(rows, item.wid, store_sid, children) if include_sources else {}
        item.parts = [PartStock(child, per, child_stock[child].available, child_stock[child].transit,
                                child_stock[child].known, inventory_sources=child_sources.get(child),
                                locked=child_stock[child].locked)
                      for child, per in parts]
        now = min(p.available // p.per_set for p in item.parts)
        later = min((p.available + p.transit) // p.per_set for p in item.parts)
        item.available = item.own_available + now
        item.transit = item.own_transit + (later - now)
        item.known = item.known or all(p.known for p in item.parts)

    if detail != 'none' and data is not None:
        if detail == 'transit':
            short = [sku for sku in skus if items[sku].transit > 0 or items[sku].own_transit > 0
                     or any(p.transit > 0 for p in items[sku].parts)]
        else:
            short = [sku for sku in skus if detail == 'all' or planned.get(sku, 0) is None
                     or items[sku].available < planned.get(sku, 0)]
        for wid in {items[sku].wid for sku in short}:
            here = [sku for sku in short if items[sku].wid == wid]
            plain = [sku for sku in here if not items[sku].combo]
            parts = [p for sku in here for p in items[sku].parts]
            transit = {sku: items[sku].transit for sku in plain}
            transit.update({p.sku: p.transit for p in parts})
            transit.update({sku: items[sku].own_transit for sku in here if items[sku].combo})
            found = breakdowns(data, tracer, plain + [p.sku for p in parts] + [s for s in here if items[s].combo],
                               wid, store_sid, transit)
            for sku in plain:
                items[sku].breakdown = found[sku]
            for sku in here:
                item = items[sku]
                if not item.combo:
                    continue
                for part in item.parts:
                    part.breakdown = found[part.sku]
                    part.breakdown.planned = 0          
                combined = [p.breakdown.scaled(p.per_set) for p in item.parts]
                own = found.get(sku, Breakdown())
                item.breakdown = combined[0] if all(d.same_as(combined[0]) for d in combined[1:]) else Breakdown()
                child_signed = item.breakdown.signed
                for field_name in ('signed', 'shipping', 'not_shipped', 'unknown', 'other'):
                    setattr(item.breakdown, field_name,
                            getattr(item.breakdown, field_name) + getattr(own, field_name))
                
                child_at = max((p.breakdown.signed_at for p in item.parts), default='') if child_signed else ''
                item.breakdown.signed_at = min((at for at in (child_at, own.signed_at) if at), default='')
                item.breakdown.planned = own.planned
                for shipment in own.shipments:
                    shipment['unit'] = '套'
                item.breakdown.shipments = own.shipments
    return items
