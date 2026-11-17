"""Read-only Lingxing FBA inventory for one authorized precision offer.

Contract: https://apidoc.lingxing.com/#/docs/Warehouse/FBAStock_v2
"""
from collections import OrderedDict
from threading import Lock
from time import monotonic, sleep

from purchase_warehouse.lingxing_openapi import _request
from .jingpu_queue import listing_quantity

_CACHE = OrderedDict()
_LOCK = Lock()
_LAST_CALL = 0.0
FIELDS = {
    'fba': 'afn_fulfillable_quantity', 'reserved': 'afn_reserved_quantity',
    'fbaInboundWorking': 'afn_inbound_working_quantity',
    'fbaInboundShipped': 'afn_inbound_shipped_quantity',
    'fbaInboundReceiving': 'afn_inbound_receiving_quantity',
    'transfers': 'reserved_fc_transfers', 'processing': 'reserved_fc_processing',
    'customerOrders': 'reserved_customerorders',
    'unsellable': 'afn_unsellable_quantity', 'researching': 'afn_researching_quantity',
    'totalFulfillable': 'total_fulfillable_quantity',
}


def parse_inventory(response, sid, asin, sku, shop):
    result = {key: None for key in FIELDS}
    result['inventoryEvidence'] = dict(available=False, source='lingxing.fbaWarehouseDetail',
                                     note='领星库存暂未取得', shared=False)
    data = response.get('data')
    if response.get('code') not in (0, '0') or not isinstance(data, list):
        return result
    total = listing_quantity(response.get('total'))
    if total is None or total != len(data):
        result['inventoryEvidence']['note'] = '领星库存结果不完整'
        return result
    matches = []
    for row in data:
        if row.get('asin') != asin or row.get('seller_sku') != sku:
            continue
        shared = str(row.get('share_type')) in ('1', '2')
        groups = {x.strip() for x in str(row.get('seller_group_name') or '').split(',')}
        members = {str(x.get('sid')) for x in row.get('fba_storage_quantity_list') or []}
        if (shared and (shop in groups or str(sid) in members)) or (
            not shared and str(row.get('sid')) == str(sid)
        ):
            matches.append(row)
    if not matches:
        result['inventoryEvidence']['note'] = '未返回精确匹配库存，不按零库存处理'
        return result
    
    keys = [(r.get('name'), r.get('fnsku'), r.get('seller_group_name')) for r in matches]
    if len(set(keys)) != len(keys):
        result['inventoryEvidence']['note'] = '库存行重复，待核验'
        return result
    for key, field in FIELDS.items():
        values = [listing_quantity(r.get(field)) for r in matches]
        result[key] = sum(values) if all(v is not None for v in values) else None
    shared = any(str(r.get('share_type')) in ('1', '2') for r in matches)
    result['inventoryEvidence'].update(
        available=result['fba'] is not None, shared=shared,
        fetchedAt=response.get('response_time'),
        note='领星共享库存池总量，多店共用，不可跨店相加' if shared else '领星当前店铺 FBA 库存',
    )
    return result


def fetch_jingpu_inventory(sid, asin, sku, shop, *, refresh=False):
    global _LAST_CALL
    key = (str(sid), asin, sku, shop)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and monotonic() - cached[0] < (5 if refresh else 300):
            return cached[1]
        sleep(max(0, 1 - (monotonic() - _LAST_CALL)))
        try:
            response = _request('/basicOpen/openapi/storage/fbaWarehouseDetail', dict(
                offset=0, length=1000, sid=str(sid), search_field='seller_sku',
                search_value=sku, is_hide_zero_stock='0', is_parant_asin_merge='0',
                query_fba_storage_quantity_list=True))
        except Exception:
            response = {'code': 'unavailable'}
        _LAST_CALL = monotonic()
        result = parse_inventory(response, *key)
        if result['inventoryEvidence']['available']:
            _CACHE[key] = (monotonic(), result)
            _CACHE.move_to_end(key)
            while len(_CACHE) > 128:
                _CACHE.popitem(last=False)
        return result


def fetch_local_batches(sku):
    """Current batch balances include purchase-order provenance; never infer FIFO."""
    global _LAST_CALL
    key = ('local_batches', sku)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and monotonic() - cached[0] < 300:
            return cached[1]
        sleep(max(0, 1 - (monotonic() - _LAST_CALL)))
        try:
            response = _request('/erp/sc/routing/data/local_inventory/getBatchDetailList', dict(
                offset=0, length=400, show_zero_stock=0,
                search_field='sku', search_value=sku))
        except Exception:
            response = {'code': 'unavailable'}
        _LAST_CALL = monotonic()
        if response.get('code') in (0, '0'):
            _CACHE[key] = (monotonic(), response)
            _CACHE.move_to_end(key)
            while len(_CACHE) > 128:
                _CACHE.popitem(last=False)
        return response
