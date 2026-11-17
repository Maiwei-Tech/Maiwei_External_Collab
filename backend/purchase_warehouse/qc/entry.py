"""质检入口只读查询：待取货与统一输入，不创建明细、取件或开工。"""
from __future__ import annotations

from datetime import datetime
import json

from sqlalchemy import Text, and_, case, cast, exists, func, or_, select

from purchase_warehouse.receiving.models import WarehousePackage as Package
from purchase_warehouse.urgency.models import WarehousePoUrgency
from purchase_warehouse.waybills import confirmed_parent_clause, normalize_waybill, package_lookup_numbers
from .models import WarehouseBoard, WarehouseQcItem as Item, WarehouseQcUnit as Unit, WarehouseQcUrgentFlag


def _like(value):
    return '%' + value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _orders(package):
    values = package.matched_orders_json or []
    if isinstance(values, str):
        values = json.loads(values)
    return {str(v.get('order_sn') if isinstance(v, dict) else v)
            for v in values if (v.get('order_sn') if isinstance(v, dict) else v)}


def _parent_matches(db, condition):
    return and_(confirmed_parent_clause(db, Package), condition)


def _active(db, *, pickup=False):
    
    has_items = exists(select(Item.id).where(Item.package_id == Package.id))
    from .quantity_operations import closed_work_unit_ids
    unit_open = or_(Item.unit_id.is_(None), ~Item.unit_id.in_(closed_work_unit_ids(db)))
    has_work = exists(select(Item.id).where(
        Item.package_id == Package.id, Item.status.notin_(['质检完成', '已终止']), unit_open))
    scope = and_(
        Package.status.in_(['已签收'] if pickup else ['已签收', '质检中']),
        or_(~has_items, has_work))
    if not pickup:
        
        reopened = exists(select(Item.id).join(Unit, Unit.id == Item.unit_id).where(
            Item.package_id == Package.id,
            Unit.status.notin_(['质检完成', '已终止']), unit_open))
        scope = or_(scope, and_(Package.status == '质检完成', reopened))
    later = exists(select(Item.id).join(Unit, Unit.id == Item.unit_id).where(
        Item.package_id == Package.id, Item.quantity_segment > 0, unit_open,
        Unit.status.notin_(['质检完成', '已终止']),
        Item.picked_at.is_(None) if pickup else True))
    q = db.query(Package).filter(or_(scope, later), Package.registration_cancelled_at.is_(None))
    if pickup:
        q = q.filter(func.coalesce(func.trim(Package.staging_location), '') != '质检台')
    return q


def _priority():
    manual = exists(select(WarehouseQcUrgentFlag.id).where(
        WarehouseQcUrgentFlag.package_id == Package.id,
        WarehouseQcUrgentFlag.cancelled_at.is_(None)))
    
    po = exists(select(WarehousePoUrgency.id).where(
        WarehousePoUrgency.active_order_sn.isnot(None),
        or_(cast(Package.matched_orders_json, Text).like(
                '%"' + WarehousePoUrgency.active_order_sn + '"%'),
            exists(select(Item.id).where(Item.package_id == Package.id,
                Item.order_sn == WarehousePoUrgency.active_order_sn)
                .correlate(Package, WarehousePoUrgency)))))
    return case((or_(manual, po), 0), else_=1)


def _page(db, query, *, limit, offset, q=None):
    total = query.count()
    packages = query.order_by(_priority(), Package.received_at, Package.id).offset(offset).limit(limit).all()
    ids = [p.id for p in packages]
    items = db.query(Item).filter(Item.package_id.in_(ids)).all() if ids else []
    manual = {f.package_id: f for f in db.query(WarehouseQcUrgentFlag).filter(
        WarehouseQcUrgentFlag.package_id.in_(ids),
        WarehouseQcUrgentFlag.cancelled_at.is_(None)).all()} if ids else {}
    from purchase_warehouse.urgency.service import status
    marks = status(db, package_ids=ids)['packages'] if ids else {}
    rows = []
    for p in packages:
        found = [r for r in items if r.package_id == p.id]
        flag = manual.get(p.id)
        po_flags = marks.get(p.id, [])
        rows.append({
            'package_id': p.id, 'logistics_no': p.logistics_no, 'status': p.status,
            'parent_logistics_no': next(iter(package_lookup_numbers(p)[1:]), None),
            'staging_location': p.staging_location, 'company': p.company,
            'received_at': p.received_at.isoformat() if p.received_at else None,
            'waited_hours': max(0, (datetime.now() - p.received_at).total_seconds() / 3600)
                            if p.received_at else None,
            'order_sns': sorted(_orders(p) | {r.order_sn for r in found if r.order_sn}),
            'skus': sorted({r.sku for r in found if r.sku}),
            'details_available': bool(found),
            'urgent': bool(flag or po_flags),
            'urgent_reason': flag.reason if flag else '；'.join(f['reason'] for f in po_flags),
            'po_urgency': po_flags,
        })
    result = {'rows': rows, 'total': total, 'more': offset + len(rows) < total,
              'offset': offset, 'limit': limit, 'complete': True}
    if q is not None:
        result['q'] = q
    return result


def pickup(db, *, limit=30, offset=0):
    return _page(db, _active(db, pickup=True), limit=limit, offset=offset)


def search(db, q, *, limit=30, offset=0):
    value = (q or '').strip()
    if not value:
        raise ValueError('请输入快递单、单元号、SKU、采购单或板号')
    if len(value) > 255 or '://' in value or value.startswith(('?', '#')):
        raise ValueError('请输入单号；二维码请使用扫码查看，不要粘贴完整链接')
    if value.startswith('MMM='):
        value = normalize_waybill(value)
    elif any(char in value for char in '{}[]\r\n'):
        raise ValueError('未识别出快递单号，请重新扫码或输入面单上的单号')
    query = _active(db)
    
    exact = query.filter(or_(Package.logistics_no == value,
        _parent_matches(db, Package.parent_logistics_no == value)))
    if exact.first() is not None:
        return _page(db, exact, limit=limit, offset=offset, q=value)
    if value.isdecimal() and len(value) <= 8:
        units = select(Item.package_id).where(Item.unit_id == int(value))
        return _page(db, query.filter(Package.id.in_(units)), limit=limit, offset=offset, q=value)
    pat = _like(value)
    matching_items = select(Item.package_id).outerjoin(Unit, Unit.id == Item.unit_id).where(or_(
        Item.sku.like(pat, escape='\\'), Item.order_sn.like(pat, escape='\\'),
        Unit.target_sku.like(pat, escape='\\'), Unit.plan_sn.like(pat, escape='\\'),
        Unit.ptp_sn.like(pat, escape='\\'), Unit.board_no.like(pat, escape='\\')))
    local_match = or_(Package.logistics_no.like(pat, escape='\\'),
        _parent_matches(db, Package.parent_logistics_no.like(pat, escape='\\')),
        cast(Package.matched_orders_json, Text).like(pat, escape='\\'),
        Package.id.in_(matching_items))
    local = query.filter(local_match)
    if (db.query(WarehouseBoard.id).filter(WarehouseBoard.board_no.like(pat, escape='\\')).first()
            or db.query(Unit.id).filter(Unit.board_no.like(pat, escape='\\')).first()):
        result = _page(db, local, limit=limit, offset=offset, q=value)
        if not result['total']:
            result['history_query'] = value
        return result
    
    
    unsnapshotted = query.filter(~exists(select(Item.id).where(
        Item.package_id == Package.id))).all()
    if not unsnapshotted:
        return _page(db, local, limit=limit, offset=offset, q=value)
    from . import source
    nos = (source.fetch_logistics_by_order_sns([value]) if value.upper().startswith('PO')
           else source.fetch_logistics_for_sku(value,
                list({number for p in unsnapshotted for number in package_lookup_numbers(p)})))
    return _page(db, query.filter(or_(local_match, Package.logistics_no.in_(nos),
                 _parent_matches(db, Package.parent_logistics_no.in_(nos)))),
                 limit=limit, offset=offset, q=value)
