"""Owner-facing risk signals from the saved full inventory snapshot; no ERP refresh."""
import time
import hashlib
import json
from collections import defaultdict
from decimal import Decimal
from threading import RLock

from fastapi import HTTPException
from auth.models import User, Department
from procurement_clearance import ledger_intake, records, service, source
from procurement_clearance.visibility import can_view_all


_inventory_lock = RLock()
_inventory_cache = {}
_owner_inputs = {}
_owner_checked = {}


def _identity_marker(identities):
    
    return hashlib.sha256(json.dumps(identities, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def inventory(bucket=0, source_marker='', daily=False):
    """Single cold loader per process; time buckets never invalidate unchanged stock."""
    from procurement_clearance import native_plans, owner_routing
    marker = source_marker or ledger_intake.marker()
    key = (marker, (native_plans.cache_marker(), owner_routing.VERSION), daily)
    with _inventory_lock:
        if key not in _inventory_cache:
            value = _load_inventory(daily)
            
            for old in list(_inventory_cache):
                if old[:2] != key[:2]:
                    del _inventory_cache[old]
                    _owner_checked.pop(old, None)
            _inventory_cache[key] = value
            _owner_checked[key] = time.monotonic()
        elif time.monotonic() - _owner_checked.get(key, 0) >= 300 and daily in _owner_inputs:
            
            
            candidates, saved, previous = _owner_inputs[daily]
            identities = source.resolve_identities({r['SKU'] for r in candidates}, cached_only=True) if candidates else {}
            identity_marker = _identity_marker(identities)
            if identity_marker != previous:
                groups, _ = service.convert(candidates, {}, identities)
                groups = _compact_groups(groups, saved)
                _inventory_cache[key] = groups, _inventory_cache[key][1]
                _owner_inputs[daily] = candidates, saved, identity_marker
            _owner_checked[key] = time.monotonic()
        groups, meta = _inventory_cache[key]
    
    current = ledger_intake.current_meta()
    from procurement_clearance.daily_products import current_patches, apply_sheets
    corrections = current_patches()
    if corrections:
        groups = {key: apply_sheets(sheets, corrections, current_stock=True) for key, sheets in groups.items()}
    return groups, {**meta, 'snapshotWarning': ledger_intake.snapshot_warning(current)}


def _clear_inventory():
    with _inventory_lock:
        _inventory_cache.clear()
        _owner_inputs.clear()
        _owner_checked.clear()


inventory.cache_clear = _clear_inventory


def _load_inventory(daily):
    items, meta = ledger_intake.snapshot()
    if not meta.get('fullInventorySnapshot'):
        raise HTTPException(409, '当前仅保存超120天台账，临界提醒需要完整库存快照')
    originals = [r for _, _, inv in items for r in inv.get('sourceRows', [])]
    candidates = [r for r in originals if (r['总库存'] > 0 if daily else r['91-119天库龄'] > 0 or r['120天以上库存'] > 0)]
    identities = source.resolve_identities({r['SKU'] for r in candidates}, cached_only=True) if candidates else {}
    groups, _ = service.convert(candidates, {}, identities)
    saved = {(wh, sku.casefold()): {'isChild': inv['isChild']} for wh, sku, inv in items} if meta.get('databaseSnapshot') else {}
    _owner_inputs[daily] = candidates, saved, _identity_marker(identities)
    return _compact_groups(groups, saved), meta


def _compact_groups(groups, saved):
    if saved:
        
        for sheets in groups.values():
            for rows in sheets.values():
                for row in rows:
                    inv = saved[(row['仓库'], row['SKU'].casefold())]
                    row['isChild'] = inv['isChild']
    
    fields = {'SKU', '品名', '仓库', '组别', '创建人（负责人）', 'planCreator', 'planRemark',
              'planSn', 'planCreatedAt', 'planQueriedAt', 'planWarehouse', 'planMatch',
              'ownerRoutingVersion', 'resolvedOwners', 'ownerRoutingError', 'ownerRoutingBasis',
              'isChild', '91-119天库龄', '120天以上库存', '在仓库存', '总库存'}
    fields.update(service.REQUIRED)
    fields.add('在途库存')
    compact = {key: {sheet: [{k: v for k, v in row.items() if k in fields} for row in rows]
                     for sheet, rows in sheets.items()} for key, sheets in groups.items()}
    return compact



def row_owner(row, mapped, departments, by_name, by_id):
    """Plan creator/administrator remark first; group is only a missing-owner fallback."""
    if row.get('assignedOwnerIds'):
        ids = set(row['assignedOwnerIds']).intersection(by_id)
        return [by_id[uid].full_name or by_id[uid].username for uid in sorted(ids)], ids, (row.get('ownerRoutingBasis') or '采购人工修正') + '（当前有效账号）'
    if row.get('ownerRoutingVersion'):
        from procurement_clearance.owner_routing import account_ids
        names = row.get('resolvedOwners', [])
        ids, problem = account_ids(names, by_name)
        basis = row.get('ownerRoutingError') or row.get('ownerRoutingBasis', '')
        return names, ids, basis + ('；' + problem if problem else '')
    from warehouse_fees.analysis import owner_missing
    from procurement_clearance.source import remark_people
    creator = str(row.get('planCreator') or '').strip()
    names = []
    basis = ''
    if creator == '超级管理员':
        names = remark_people(row.get('planRemark'))
        basis = '领星最新有效采购计划备注（超级管理员）'
    elif not owner_missing(creator):
        names = [creator]
        basis = '领星最新有效采购计划创建人'
    if names:
        if row.get('planMatch') == 'cross_warehouse':
            basis += '（同仓无计划，按SKU跨仓补充）'
        
        
        ids = {by_name[name][0].id for name in names if len(by_name[name]) == 1}
        if len(ids) != len(names):
            basis += '；部分姓名未匹配唯一在用门户账号'
        return names, ids, basis
    candidates = mapped.get('ownerCandidates', [])
    if not candidates:
        candidates = [by_id[uid].full_name or by_id[uid].username
                      for uid in departments[row.get('组别', '')].intersection(by_id)]
    candidates = sorted(set(candidates))
    if len(candidates) == 1:
        name = candidates[0]
        ids = {by_name[name][0].id} if len(by_name[name]) == 1 else set()
        return [name], ids, '领星负责人缺失，按数据库组别补充' + ('；门户账号待核对' if not ids else '')
    return [], set(), ('领星负责人缺失，组别对应多人，待确认' if candidates
                          else '领星负责人缺失，组别无可用负责人')


def calculate(groups, meta, user, owner_id=None, kind='', q='', page=1, *, wide=False, page_size=10):
    from auth.utils import is_admin
    from auth.data_scope import resolve_data_scope
    wide = wide or is_admin(user)
    if kind not in {'', 'near120', 'aged120'}:
        raise HTTPException(422, '库存提醒类型不支持')
    from warehouse_fees.analysis import attach_owners
    rows = [r for sheets in groups.values() for values in sheets.values() for r in values]
    
    mapping = [dict(group=r.get('组别', ''), owner=service.display_creator(r)) for r in rows]
    warning = '；'.join(w for w in [meta.get('snapshotWarning', ''), attach_owners(mapping)] if w)
    merged = {}
    owners = {}
    owner_groups = defaultdict(set)
    with records.SessionLocal() as db:
        scope = None if wide else resolve_data_scope(user, db)
        users = db.query(User.id, User.full_name, User.username, User.is_active).filter(User.is_active.is_(True)).all()
        by_name = defaultdict(list)
        for person in users: by_name[person.full_name or person.username].append(person)
        departments = defaultdict(set)
        for dept in db.query(Department.name, Department.head_user_ids).all(): departments[dept.name].update(dept.head_user_ids or [])
        by_id = {p.id: p for p in users}
    for row, mapped in zip(rows, mapping):
        person_names, ids, owner_basis = row_owner(row, mapped, departments, by_name, by_id)
        visible_ids = ids if wide else {uid for uid in ids if uid == user.id or scope.allows_person(by_id[uid].full_name)}
        if not wide and not visible_ids:
            continue
        for uid in ids:
            matches_kind = not kind or row['120天以上库存' if kind == 'aged120' else '91-119天库龄'] > 0
            if matches_kind and uid in visible_ids:
                owners[uid] = by_id[uid].full_name or by_id[uid].username
                if row.get('组别'): owner_groups[uid].add(row['组别'])
        if owner_id is not None and owner_id not in visible_ids: continue
        names = '、'.join(person_names)
        if q and q.casefold() not in ' '.join([row['SKU'], row['品名'], row['仓库'], row.get('组别', ''), names]).casefold(): continue
        key = (row['仓库'], row['SKU'].casefold())
        item = merged.setdefault(key, dict(sku=row['SKU'], name=row['品名'], warehouse=row['仓库'],
            group=row.get('组别', ''), owner=names or '负责人待核对', ownerBasis=owner_basis, planSn=row.get('planSn', ''),
            planCreatedAt=row.get('planCreatedAt', ''), planQueriedAt=row.get('planQueriedAt', ''),
            planWarehouse=row.get('planWarehouse', ''), planMatch=row.get('planMatch', ''),
            isChild=bool(row.get('isChild')), near120=0, aged120=0, stock=0, totalStock=0))
        item['near120'] += row['91-119天库龄']
        item['aged120'] += row['120天以上库存']
        item['stock'] += row['在仓库存']
        item['totalStock'] += row.get('总库存', row['在仓库存'])
    summary = dict(nearProducts=0, agedProducts=0, nearQuantity=0, agedQuantity=0)
    result = []
    for item in merged.values():
        rate = Decimal('0.10' if item['isChild'] else '0.30')
        item.update(rate=str(rate), nearMonthly=str(service.money(item['near120'] * rate)),
                    agedMonthly=str(service.money(item['aged120'] * rate)),
                    agedRatio=str(service.money(Decimal(item['aged120']) / item['stock'] * 100)) if item['stock'] > 0 else None)
        if item['near120']:
            summary['nearProducts'] += 1
            summary['nearQuantity'] += item['near120']
        if item['aged120']:
            summary['agedProducts'] += 1
            summary['agedQuantity'] += item['aged120']
        if not kind or item[kind] > 0: result.append(item)
    result.sort(key=lambda r: (-r['aged120'], -r['near120'], r['warehouse'], r['sku']) if kind == 'aged120'
                else (-r['near120'], -r['aged120'], r['warehouse'], r['sku']))
    summary['nearMonthly'] = str(service.money(sum((Decimal(r['nearMonthly']) for r in merged.values()), Decimal(0))))
    summary['agedMonthly'] = str(service.money(sum((Decimal(r['agedMonthly']) for r in merged.values()), Decimal(0))))
    return dict(ownerScope={'kind': 'all' if wide else scope.kind, 'label': '全部负责人' if wide else '本人及组内成员' if scope.kind == 'team' else '仅本人'},
                ready=True, warning=warning, queriedAt=meta.get('queriedAt', ''), sourceNote=meta.get('sourceNote', '每日同步完整库存快照'), summary=summary,
                owners=[dict(id=uid, name=name, groups=sorted(owner_groups[uid])) for uid, name in sorted(owners.items(), key=lambda p:p[1])],
                total=len(result), items=result if page_size is None else result[(page-1)*page_size:page*page_size],
                basis='91–119天库存为临界提醒，不能推断逐件到期日；按在仓量测算，成品0.30元/个/月、子体0.10元/个/月；非实际结算费。')


def listing(user, owner_id=None, kind='', q='', page=1):
    try:
        groups, meta = inventory(0, ledger_intake.marker())
        return calculate(groups, meta, user, owner_id, kind, q, page)
    except (HTTPException, service.ConversionError, OSError) as exc:
        return dict(ready=False, warning=str(getattr(exc, 'detail', str(exc))), owners=[], summary={}, total=0, items=[], queriedAt='')
