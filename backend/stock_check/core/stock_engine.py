"""门户库存查询的计算与回包函数；不监听 HTTP 或注册审批任务。"""
import base64
import logging

from stock_check.core import runtime as sc
from stock_check.core import stock_query
from stock_check.core import stock_store

MAX_LINES = 300
logger = logging.getLogger(__name__)



def warehouse_name(wid, cfg):
    return (cfg.get('warehouse_names') or {}).get(str(wid)) or '仓库 %s' % wid


def item_payload(item, need, cfg, *, include_signed=False, inventory_stores=None):
    """一个 SKU 一条：ItemStock 的字段（组合品的可用、在途是套数）+ 仓库名、计划发货、够不够。"""
    data = item.to_dict(include_sources=inventory_stores is not None)
    if inventory_stores is not None:
        for stock in [data, *data['parts']]:
            sources = stock.get('inventory_sources')
            if sources is None:
                stock.pop('inventory_sources', None)
                continue
            by_owner = {source['seller_id']: source for source in sources}
            stock['inventory_sources'] = [
                dict(by_owner.get(sid, {'seller_id': sid, 'available': 0, 'transit': 0}), store=name)
                for sid, name in [('0', '公共库存'), *inventory_stores.items()]]
        if item.combo and item.inventory_sources is not None:
            data['components_available'] = item.available - item.own_available
            data['components_transit'] = item.transit - item.own_transit
    data['available_signed'] = stock_query.available_with_signed(item)
    if include_signed:
        data['signed_quantity'] = stock_query.signed_quantity(item)
    for part, payload in zip(item.parts, data['parts']):
        payload['available_signed'] = stock_query.available_with_signed(part)
        if include_signed:
            payload['signed_quantity'] = stock_query.signed_quantity(part)
    data.pop('own_available', None)
    data.pop('own_transit', None)
    data['warehouse'] = warehouse_name(item.wid, cfg)
    data['planned'] = need
    data['short'] = need is not None and item.available < need
    return data


def store_note(store, sid):
    if sid:
        return ''
    if store:
        return '店铺 %s 在领星里没对上，只算了公共库存' % store
    return '没填店铺，只算了公共库存'


def meta_payload(cfg):
    names = cfg.get('warehouse_names') or {}
    return {'ok': True,
            'warehouses': [{'wid': str(wid), 'name': name} for wid, name in names.items()],
            'rule': 'SKU 以 %s 开头查%s，其余查%s' % (cfg.get('ph_prefix') or 'PH', warehouse_name(cfg['ph_wid'], cfg),
                                               warehouse_name(cfg['other_wid'], cfg)),
            'max_lines': MAX_LINES, 'store_query_enabled': True, 'multi_store_query_enabled': True,
            'max_store_skus': stock_store.MAX_STORE_SKUS}


def plan_payload(result, cfg, *, include_signed=False):
    stock, planned = result.stock or {}, result.planned or {}
    items = getattr(result, 'portal_items', None) if include_signed else None
    body = {'ok': True, 'text': result.text, 'file_name': result.filename,
            'file_b64': base64.b64encode(result.content).decode('ascii'), 'skus': result.sku_count,
            'converted': result.converted, 'traced': result.traced, 'store': result.store,
            'shipper': result.shipper, 'store_matched': bool(result.sid), 'note': result.note,
            'items': items if items is not None else [item_payload(item, planned.get(sku, 0), cfg, include_signed=include_signed,
                                  inventory_stores=getattr(result, 'inventory_stores', None) if include_signed else None)
                      for sku, item in stock.items()]}
    metadata = getattr(result, 'processing_reservations', None) if include_signed else None
    if metadata is not None:
        body['processing_reservations'] = metadata
    return body


def plan_reservations(stock, planned, cfg, lingxing, data, sid, inventory_stores):
    """门户上传在原查询会话内附加提示；历史审批调用默认不进入这里。"""
    from stock_check.core.stock_reservations import attach_processing_reservations

    items = [item_payload(item, planned.get(sku, 0), cfg, include_signed=True,
                          inventory_stores=inventory_stores) for sku, item in stock.items()]
    pending = [item for item in items if item.get('transit', 0) > 0
               or any(part.get('transit', 0) > 0 for part in item.get('parts') or [])]
    if not pending:
        return items, {'status': 'ready', 'checked_at': '', 'note': ''}
    try:
        sids = sid if isinstance(sid, list) else [sid] if sid else []
        metadata = attach_processing_reservations(
            items, lingxing, data, store_sids=sids, store_names=inventory_stores or {},
            warehouse_names=cfg.get('warehouse_names') or {})
    except Exception as error:
        logger.warning('event=stock_check.processing_reservations.unavailable error_type=%s', type(error).__name__)
        metadata = {'status': 'unavailable', 'checked_at': '', 'note': '加工预留暂未核实，请核对后填写数量。'}
        
        for item in items:
            for entry in [item, *(item.get('parts') or [])]:
                entry.pop('processing_reservation', None)
        for item in pending:
            item['processing_reservation'] = dict(metadata, quantity=None, reference_quantity=None, details=[])
            for part in item.get('parts') or []:
                if part.get('transit', 0) > 0:
                    part['processing_reservation'] = dict(metadata, quantity=None, reference_quantity=None, details=[])
    return items, metadata




def parse_query(body, cfg):
    """→ (店铺, 仓库, {sku: 数量或 None})；输入不对抛 StockProblem。同一 SKU 多行数量相加，有一行没填就当没填。"""
    if not isinstance(body, dict) or not isinstance(body.get('lines'), list):
        raise sc.StockProblem('请求格式不对。')
    if len(body['lines']) > MAX_LINES:
        raise sc.StockProblem('一次最多查 %d 个 SKU，请分几次查。' % MAX_LINES)
    planned = {}
    for line in body['lines']:
        sku = str(line.get('sku') or '').strip() if isinstance(line, dict) else ''
        if not sku:
            continue
        if len(sku) > 64:
            raise sc.StockProblem('SKU 太长：%s…' % sku[:40])
        qty = line.get('qty')
        if qty is not None and (isinstance(qty, bool) or not isinstance(qty, int) or qty < 0):
            raise sc.StockProblem('%s 的数量要是不小于 0 的整数。' % sku)
        if sku in planned:
            planned[sku] = None if planned[sku] is None or qty is None else planned[sku] + qty
        else:
            planned[sku] = qty
    if not planned:
        raise sc.StockProblem('没有要查的 SKU。')
    warehouse = str(body.get('warehouse') or 'auto').strip()
    if warehouse != 'auto' and warehouse not in (cfg.get('warehouse_names') or {}):
        raise sc.StockProblem('没有这个仓库：%s。' % warehouse)
    return str(body.get('store') or '').strip()[:32], warehouse, planned


def parse_warehouse_ids(body, cfg):
    """网站显式选仓；空列表沿用自动/旧单仓规则，仓 ID 只来自配置白名单。"""
    values = body.get('warehouse_ids', [])
    if not isinstance(values, list) or len(values) > 100 or any(type(wid) is not int or wid <= 0 for wid in values):
        raise sc.StockProblem('仓库 ID 必须是正整数列表。')
    warehouse = str(body.get('warehouse') or 'auto').strip()
    if values and warehouse != 'auto':
        raise sc.StockProblem('单仓与多仓不能同时指定。')
    names = cfg.get('warehouse_names') or {}
    selected = list(dict.fromkeys(str(wid) for wid in values))
    if any(wid not in names for wid in selected) or warehouse != 'auto' and warehouse not in names:
        raise sc.StockProblem('请选择有效的查询仓库。')
    return selected


def run_query(body, cfg, lingxing_factory=None, data=sc.AUTO, tracer_factory=sc.AUTO):
    """贴 SKU 查：口径同审批评论（本店＋公共、组合品按套）；选仓默认按 SKU 规则，也可以整批指定一个仓。"""
    store, warehouse, planned = parse_query(body, cfg)
    lingxing_factory = lingxing_factory or (lambda: sc.open_lingxing(cfg))
    if data is sc.AUTO:
        data = sc.open_purchase_data(cfg)
    if tracer_factory is sc.AUTO:
        tracer_factory = (lambda: sc.open_tracer(cfg)) if data is not None else None
    wid_for = (lambda sku: sc.warehouse_for(sku, '', cfg)) if warehouse == 'auto' else (lambda sku: warehouse)
    lingxing = lingxing_factory()
    tracer = tracer_factory() if tracer_factory else None
    try:
        sid = sc.store_sid(lingxing.sellers(), store) if store else None
        items = stock_query.query(lingxing, list(planned), wid_for=wid_for, store_sid=sid, planned=planned,
                                  data=data, tracer=tracer, detail='short')
    finally:
        lingxing.close()
        if tracer is not None:
            tracer.close()
    return {'ok': True, 'store': store, 'store_matched': bool(sid), 'note': store_note(store, sid),
            'items': [item_payload(items[sku], planned[sku], cfg) for sku in planned],
            'traced': tracer.calls if tracer is not None else 0}
