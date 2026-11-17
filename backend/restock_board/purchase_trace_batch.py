"""Selected-offer receipt checks, using the existing trace ledger and quota guard."""
from datetime import datetime
from types import SimpleNamespace
import re

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from mwkj2_api.inventory_router import _resolve_restock_operator_scope
from .purchase_action_models import PurchaseAction
from .purchase_action_source import attach_latest_trace, load_source
from . import purchase_actions as trace


def resolve_targets(conn, db, user, targets, resolve, identity_of):
    if not targets or len(targets) > 1000:
        raise HTTPException(422, "请选择1至1000个商品核查采购物流")
    frozen = {}
    for target in targets:
        identity = identity_of(resolve(conn, db, user, target))
        frozen[tuple(identity[key] for key in ('sid', 'asin', 'seller_sku', 'local_sku'))] = identity
    identities = [frozen[key] for key in sorted(frozen)]
    names = _resolve_restock_operator_scope(user, db)
    if names is not None:
        sids = sorted({identity['sid'] for identity in identities})
        query = text('SELECT sid,Merchandising FROM amz_shop_list WHERE sid IN :sids').bindparams(bindparam('sids', expanding=True))
        owners = {str(row['sid']): row['Merchandising'] for row in conn.execute(query, {'sids': sids}).mappings()}
        if any(owners.get(sid) not in names for sid in sids):
            raise HTTPException(403, "所选商品运营不在当前权限范围内")
    return identities


def selected_source(conn, db, user, targets, resolve, identity_of):
    return load_selected_source(conn, db, user, resolve_targets(conn, db, user, targets, resolve, identity_of))


def load_selected_source(conn, db, user, identities):
    orders, seen, sources, order_targets = {}, {}, {}, {}
    for identity in identities:
        key = (identity['sid'], identity['local_sku'])
        if key not in sources:
            sources[key] = load_source(conn, db, user, identity, pending_only=True)
        for raw in sources[key]['orders']:
            order_targets.setdefault(raw['order_sn'], {})[key] = identity
            order = orders.setdefault(raw['order_sn'], dict(order_sn=raw['order_sn'], order_time=raw['order_time'],
                         products=[], logistics=[], items=[]))
            for item in raw['items']:
                item_key = (raw['order_sn'], item['item_id'])
                if item['item_id'] is None:
                    raise HTTPException(409, "采购明细身份缺失，请先核实同步数据")
                if item_key in seen:
                    if {key: value for key, value in seen[item_key].items() if key not in ('plan_sns', 'product_name')} != {
                            key: value for key, value in item.items() if key not in ('plan_sns', 'product_name')}:
                        raise HTTPException(409, "同一采购明细数量或归属冲突，请先核实同步数据")
                    continue
                seen[item_key] = item
                if len(seen) > 5000:
                    raise HTTPException(422, '本批待核采购明细超过5000条，请缩小商品范围')
                order['items'].append(item)
            for log in raw['logistics']:
                log = dict(log, tracking=str(log.get('tracking') or '').strip().upper())
                if log not in order['logistics']:
                    order['logistics'].append(log)
            if len(orders) > 500:
                raise HTTPException(422, '本批待核采购单超过500单，请缩小商品范围')
    for order in orders.values():
        quantities, names = {}, {}
        for item in order['items']:
            pending = trace_qty(item)
            quantities[item['sku']] = quantities.get(item['sku'], 0) + pending
            if name := str(item.get('product_name') or '').strip():
                names.setdefault(item['sku'], name)
        order['products'] = [dict(sku=sku, product_name=names.get(sku), pending=count)
                             for sku, count in sorted(quantities.items())]
    data = dict(targets=identities, selected_count=len(identities), orders=list(orders.values()),
        order_targets={sn:list(values.values()) for sn,values in order_targets.items()})
    attach_latest_trace(db, user, data, canonical=True)
    return data


def trace_qty(item):
    from .purchase_evidence import qty
    real, entered, returned = (qty(item.get(key)) for key in ('purchased', 'entered', 'returned'))
    if None in (real, entered, returned) or entered != 0 or real <= returned:
        raise HTTPException(409, "采购未入库数量已变化，请重新读取所选商品")
    return real - returned


def pack_orders(source, order_sns):
    indexed = {order['order_sn']: order for order in source['orders']}
    selected = list(dict.fromkeys(order_sns))
    if not set(selected) <= indexed.keys():
        raise HTTPException(403, "采购单不属于所选商品当前待核范围，请重新读取")
    _, _, carriers = trace.trace_config()
    batches, batch, keys = [], [], set()
    for sn in selected:
        own = {trace.trace_key(trace.trace_carrier(log['company'], carriers) or log['company'], log['tracking'])
               for log in indexed[sn]['logistics'] if re.fullmatch(r'[A-Z0-9-]{6,100}', log['tracking'].strip().upper())}
        if len(own) > 20:
            raise HTTPException(422, f'{sn} 单张采购单超过20个有效运单，请单独核查')
        if batch and (len(batch) >= 20 or len(keys | own) > 20):
            batches.append(batch)
            batch, keys = [], set()
        batch.append(sn)
        keys |= own
    if batch:
        batches.append(batch)
    return batches


def source_preview(db, source):
    previews = [trace.trace_preview(db, source, batch, reuse_signed_only=True)
                for batch in pack_orders(source, [order['order_sn'] for order in source['orders']])]
    tracks = {(sn, track['key']): track for preview in previews for track in preview['tracks'] for sn in track['order_sns']}
    can_query = {track['key'] for preview in previews for track in preview['tracks'] if track['can_query']}
    _, _, carriers = trace.trace_config()
    skipped = [item for preview in previews for item in preview['skipped']]
    for order in source['orders']:
        for log in order['logistics']:
            company = log['company'].strip()
            key = trace.trace_key(trace.trace_carrier(company, carriers) or company, log['tracking'])
            match = tracks.get((order['order_sn'], key))
            log.update(key=match['key'] if match else '', cached=match['cached'] if match else None,
                       can_query=bool(match and match['can_query']))
            if match and match.get('reason'):
                log['reason'] = match['reason']
            elif not match:
                log['reason'] = '无有效运单，跳过物流查询'
        if not any(log.get('key') for log in order['logistics']):
            skipped.append(dict(order_sn=order['order_sn'], reason='无有效运单，跳过物流查询'))
    token, limit, _ = trace.trace_config()
    return {**source, 'enabled': bool(token and limit), 'daily_limit': limit,
            'query_count': len(can_query), 'skipped': skipped}


def preview_batch(db, user, source, order_sns, request_id):
    batches = pack_orders(source, order_sns)  
    fingerprint = trace.digest([source['targets'], sorted(set(order_sns)), request_id])
    trace.guard(db)
    prior = db.query(PurchaseAction).filter(PurchaseAction.owner_id == user.id,
        PurchaseAction.kind == 'trace', PurchaseAction.payload['request_id'].as_string() == request_id,
        PurchaseAction.payload['selected_batch'].as_boolean() == True).limit(501).all()
    if len(prior) > 500 or any(action.payload.get('request_fingerprint') != fingerprint for action in prior):
        raise HTTPException(409, "本次预览ID已用于另一组商品或采购单，请重新预览")
    try:
        reuse_after = datetime.fromisoformat(prior[0].payload['preview_started_at']) if prior else trace.now()
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, '物流核查批次时间异常，请读取原结果')
    previews = [trace.trace_preview(db, source, batch, reuse_signed_only=True, reuse_after=reuse_after) for batch in batches]
    existing = {action.payload['batch_index']: action for action in prior}
    if (len(existing) != len(prior) or any(index >= len(batches) or action.payload.get('order_sns') != batches[index]
            or action.payload.get('targets') != source['targets'] for index, action in existing.items())):
        raise HTTPException(409, '本次采购物流关联已变化，请使用新请求编号重新预览')
    actions = []
    for index, (batch, payload) in enumerate(zip(batches, previews)):
        payload.update(order_sns=batch, selected_batch=True, request_id=request_id,
                       request_fingerprint=fingerprint, batch_index=index,
                       targets=source['targets'],
                       order_targets={sn:source.get('order_targets', {}).get(sn, source['targets']) for sn in batch},
                       preview_started_at=reuse_after.isoformat(sep=' '))
        action = existing.get(index) or trace.prepare(db, user.id, {'targets': source['targets']}, 'trace', payload)
        actions.append(trace.serialize(action))
    tracks = {track['key']: track for action in actions for track in action['payload']['tracks']}
    can_query = {track['key'] for action in actions for track in action['payload']['tracks'] if track['can_query']}
    token, limit, _ = trace.trace_config()
    return dict(actions=actions, query_count=len(can_query),
                enabled=bool(token and limit), daily_limit=limit, selected_count=source['selected_count'],
                order_count=len(set(order_sns)), track_count=len(tracks))


def authorize_batch(conn, db, user, action, resolve, identity_of):
    if (action.kind != 'trace' or set(action.identity) != {'targets'} or action.payload.get('selected_batch') is not True
            or action.payload.get('reuse_signed_only') is not True):
        raise HTTPException(403, "不是所选商品的批量物流核查")
    frozen = action.identity['targets']
    if action.payload.get('targets') != frozen:
        raise HTTPException(409, "物流核查商品范围不一致，请读取原操作")
    if (not isinstance(frozen, list) or not 1 <= len(frozen) <= 1000
            or any(not isinstance(item, dict) or set(item) != {'sid', 'asin', 'seller_sku', 'local_sku'}
                   or not all(isinstance(value, str) and value.strip() for value in item.values()) for item in frozen)):
        raise HTTPException(409, "批量物流商品范围不完整，请重新预览")
    identities = [SimpleNamespace(**item) for item in frozen]
    resolved = resolve_targets(conn, db, user, identities, resolve, identity_of)
    if resolved != frozen:
        raise HTTPException(409, "商品映射已变化，请核实原操作后重新预览")
    return resolved


def batch_source_targets(action, identities):
    """Only reload the SKU sources of this 20-order batch after full ACL checks."""
    mapping = action.payload.get('order_targets')
    if mapping is None:
        return identities
    wanted = []
    for sn in action.payload['order_sns']:
        values = mapping.get(sn)
        if not isinstance(values, list) or not values or any(item not in identities for item in values):
            raise HTTPException(409, '原采购单商品关联不完整，请重新读取原批次')
        for item in values:
            if item not in wanted:
                wanted.append(item)
    return wanted
