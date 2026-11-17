"""Precision purchase balance belongs to the purchaser, not every SKU listing."""
from sqlalchemy import bindparam, text
from .jingpu_queue import listing_quantity


def fetch_jingpu_purchase(conn, *, operator, sid, local_sku):
    result = dict(buying=None, operatorSharedBuying=None, local=None,
                  purchaseOwnershipNote='采购未入库量归属待核验')
    if not operator or not local_sku:
        return result
    
    rows = conn.execute(text('''
        SELECT i.order_sn,i.item_id,i.sid,i.quantity_real,i.quantity_entry,
               i.quantity_return,o.synced_at
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE i.sku=:sku AND o.opt_realname=:owner
          AND i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
          AND o.status<>-1 AND COALESCE(o.sub_status,0)<>7
          AND (i.sid=:sid OR i.sid IS NULL OR i.sid=0)
        LIMIT 1001
    '''), dict(sku=local_sku, owner=operator, sid=str(sid))).mappings().all()
    if len(rows) > 1000:
        return result
    shop_qty, shared_qty, seen = 0, 0, set()
    for row in rows:
        key = (row['order_sn'], row['item_id'])
        if key in seen:
            return result
        seen.add(key)
        real, entered, returned = [listing_quantity(row[k]) for k in
                                   ('quantity_real', 'quantity_entry', 'quantity_return')]
        if any(v is None for v in (real, entered, returned)):
            return result
        pending = max(0, real - entered - returned)
        if str(row['sid']) == str(sid):
            shop_qty += pending
        else:
            shared_qty += pending
    result.update(buying=shop_qty, operatorSharedBuying=shared_qty,
                  purchaseOwnershipNote='采购未入库量按采购单采购人归属；无店铺记录为该运营共享，各店不可相加。')
    return result


def attribute_local_batches(response, *, sku, sid, operator, owners):
    """Mixed-owner or untraceable batches remain unknown, not allocated pro rata."""
    result = dict(local=None, operatorSharedLocal=None,
                  localOwnershipNote='本地批次采购归属待核验')
    data = response.get('data')
    if (response.get('code') not in (0, '0') or not isinstance(data, list)
            or listing_quantity(response.get('total')) != len(data)):
        return result
    shop_qty, shared_qty, seen = 0, 0, set()
    for row in data:
        if row.get('sku') != sku:
            continue
        key = (row.get('wid'), row.get('batch_no'), row.get('store_id'))
        qty = listing_quantity(row.get('good_num'))
        if not row.get('batch_no') or key in seen or qty is None:
            return result
        seen.add(key)
        if qty == 0:
            continue
        refs = row.get('purchase_order_sns')
        if not isinstance(refs, list) or not refs or any(ref not in owners for ref in refs):
            return result
        names = {owners[ref] for ref in refs}
        if len(names) != 1 or not next(iter(names)):
            return result
        if operator not in names:
            continue
        store = str(row.get('store_id') or '0')
        if store == str(sid):
            shop_qty += qty
        elif store == '0':
            shared_qty += qty
    result.update(local=shop_qty, operatorSharedLocal=shared_qty,
                  localOwnershipNote='领星批次可用量按关联采购单采购人归属；无店铺批次为运营共享，各店不可相加。',
                  localInventoryAt=response.get('response_time'))
    return result


def fetch_jingpu_local(conn, *, operator, sid, local_sku):
    from .jingpu_inventory import fetch_local_batches
    if not local_sku or not operator:
        return dict(local=None, operatorSharedLocal=None, localOwnershipNote='商品采购归属待核验')
    response = fetch_local_batches(local_sku)
    data = response.get('data') if isinstance(response.get('data'), list) else []
    refs = {ref for row in data if row.get('sku') == local_sku
            and isinstance(row.get('purchase_order_sns'), list)
            for ref in row['purchase_order_sns'] if isinstance(ref, str)}
    owners = {}
    if refs and len(refs) <= 1000:
        query = text('SELECT order_sn,opt_realname FROM erp_purchase_orders WHERE order_sn IN :refs').bindparams(bindparam('refs', expanding=True))
        owners = {r['order_sn']: r['opt_realname'] for r in conn.execute(query, {'refs': sorted(refs)}).mappings()}
    return attribute_local_batches(response, sku=local_sku, sid=sid, operator=operator, owners=owners)
