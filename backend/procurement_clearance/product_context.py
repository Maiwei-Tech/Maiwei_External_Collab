"""Exact-product evidence and explicit operator handoff, with live scope checks."""
import copy
from fastapi import HTTPException
from sqlalchemy import select, text
from auth.models import User
from procurement_clearance import records, retention, daily_plans, daily_products, owner_risks, owner_workspace, workflow, plan_sync
from procurement_clearance.models import ClearanceLiveItem as Item, ClearancePlanRevision as Revision, ClearanceAssignment as Assignment, ClearanceReview as Review, ClearanceConversion as Conversion


def resolve(db, user, context, *, writing=False):
    """A client supplies a context, never a trusted SKU or permission scope."""
    row, revision = None, 0
    if context.get('taskId'):
        task = owner_workspace.allowed_query(db, user).filter(Assignment.id == context['taskId']).one_or_none()
        if task is None:
            raise HTTPException(404, '任务不存在或无权限')
        run = db.execute(select(Conversion).where(Conversion.id == task.conversion_id).with_for_update() if writing else select(Conversion).where(Conversion.id == task.conversion_id)).scalar_one()
        review = db.execute(select(Review).where(Review.conversion_id == task.conversion_id, Review.file_key == task.file_key).with_for_update() if writing else select(Review).where(Review.conversion_id == task.conversion_id, Review.file_key == task.file_key)).scalar_one()
        db.refresh(task)
        row = next((r for r in workflow.scoped_rows(task, review.payload) if r['rowId'] == context.get('rowId')), None)
        revision = task.version
        if writing and (not owner_workspace.can_edit(user, task, run) or review.status != 'assigned' or task.status in {'submitted', 'finalized'}):
            raise HTTPException(409, '当前任务只读或已进入审批，请刷新')
    elif context.get('runId'):
        if not daily_plans.procurement_access(user):
            raise HTTPException(403, '无采购批次权限')
        owner = records.reader_owner(user.id, context['runId'])
        run = db.execute(select(Conversion).where(Conversion.id == context['runId']).with_for_update() if writing else select(Conversion).where(Conversion.id == context['runId'])).scalar_one()
        review = db.execute(select(Review).where(Review.conversion_id == run.id, Review.file_key == context.get('fileKey')).with_for_update() if writing else select(Review).where(Review.conversion_id == run.id, Review.file_key == context.get('fileKey'))).scalar_one_or_none()
        if not review:
            raise HTTPException(404, '文件不存在')
        if writing and (owner != user.id or plan_sync.approval_locked(run)):
            raise HTTPException(409, '当前批次不可修改，审批版本保留')
        row = next((r for rows in review.payload['sheets'].values() for r in rows if r['rowId'] == context.get('rowId')), None)
        revision = review.version
    else:
        identity = context.get('identity')
        if not identity:
            raise HTTPException(422, '缺少商品上下文')
        if daily_plans.procurement_access(user):
            item = db.get(Item, identity)
            if item and item.active and not item.plan.get('deleted') and item.inventory.get('aged120', 0) > 0:
                row = {'SKU': item.sku, '仓库': item.warehouse, '品名': item.inventory.get('name', ''),
                       'resolvedOwners': item.plan.get('correction', {}).get('ownerNames') or item.inventory.get('resolvedOwners', [])}
        else:
            groups, meta = daily_plans.groups()
            scoped = {key: {sheet: [r for r in rows if retention.key(r['仓库'], r['SKU']) == identity]
                           for sheet, rows in sheets.items()} for key, sheets in groups.items()}
            visible = owner_risks.calculate(scoped, meta, user, kind='aged120', page_size=None)
            if visible['items']:
                found = visible['items'][0]
                row = {'SKU': found['sku'], '仓库': found['warehouse'], '品名': found['name'], 'resolvedOwners': found['owner'].split('、')}
    if row is None:
        raise HTTPException(404, '商品不存在或无处理权限')
    if not row.get('仓库') or not row.get('SKU'):
        raise HTTPException(409, '商品仓库或SKU依据缺失，请采购核对后重试')
    identity = retention.key(row['仓库'], row['SKU'])
    query = select(Item).where(Item.id == identity)
    item = db.execute(query.with_for_update().execution_options(populate_existing=True) if writing else query).scalar_one_or_none()
    if item and item.plan.get('deleted'):
        raise HTTPException(404, '商品已移除')
    if writing and not (context.get('runId') or context.get('taskId')):
        if not item or not item.active or item.inventory.get('aged120', 0) <= 0:
            raise HTTPException(409, '商品已不在当前超龄库存中，请刷新')
        owner_ids = item.plan.get('correction', {}).get('fields', {}).get('ownerIds')
        allowed = owner_workspace.allowed_user_ids(db, user)
        if not daily_plans.procurement_access(user) and owner_ids and allowed is not None and not set(owner_ids).intersection(allowed):
            raise HTTPException(404, '商品已转交或无处理权限')
    return row, item, revision


def describe(user, context):
    with records.SessionLocal() as db:
        row, item, revision = resolve(db, user, context)
        return {'sku': row['SKU'], 'warehouse': row['仓库'], 'name': row.get('品名', ''),
                'version': item.version if item else 0, 'contextVersion': revision}


def candidates(user, context, q):
    with records.SessionLocal() as db:
        resolve(db, user, context)
        q = q.strip()
        
        query = db.query(User).filter(User.is_active.is_(True))
        if q:
            query = query.filter(User.full_name.contains(q, autoescape=True))
        users = query.order_by(User.full_name, User.id).limit(100).all()
        from collections import Counter
        from procurement_clearance.assignment_rules import PREFIX_ACCOUNT_IDS
        users = [u for u in users if u.full_name not in PREFIX_ACCOUNT_IDS or u.id == PREFIX_ACCOUNT_IDS[u.full_name]]
        names = Counter(u.full_name for u in users)
        return {'items': [{'id': u.id, 'name': u.full_name, 'group': '、'.join(d.name for d in u.departments),
                           'account': u.username if names[u.full_name] > 1 else ''} for u in users]}


def transfer(user, context, version, context_version, target_id):
    with records.SessionLocal() as db:
        row, item, revision = resolve(db, user, context, writing=True)
        if revision != context_version or (item.version if item else 0) != version:
            raise HTTPException(409, '商品或任务已更新，请重新核对转交')
        target = db.get(User, target_id)
        if not target or not target.is_active:
            raise HTTPException(422, '接收人不存在或已停用')
        from procurement_clearance.assignment_rules import PREFIX_ACCOUNT_IDS
        if target.full_name in PREFIX_ACCOUNT_IDS and target.id != PREFIX_ACCOUNT_IDS[target.full_name]:
            raise HTTPException(422, '该姓名存在已确认的门户账号，请重新选择负责人')
        current_ids = (item.plan.get('correction', {}).get('fields', {}).get('ownerIds') if item else None) or row.get('assignedOwnerIds')
        if current_ids == [target_id] or row.get('resolvedOwners') == [target.full_name or target.username]:
            raise HTTPException(422, '该人员已是当前负责人，无需重复转交')
        identity = retention.key(row['仓库'], row['SKU'])
        if item is None:
            inv = {en: row.get(cn, 0) for en, cn in daily_products.TOTALS.items()}
            inv.update(name=row.get('品名', ''), group=row.get('组别', ''), isChild=bool(row.get('isChild')), sourceRows=[copy.deepcopy(row)])
            item = Item(id=identity, sku=row['SKU'], warehouse=row['仓库'], active=0, inventory=inv,
                        plan={}, version=0, fee={}, updated_at=records.now())
            db.add(item)
        previous = copy.deepcopy(item.plan)
        item.version += 1
        plan = copy.deepcopy(item.plan)
        correction = copy.deepcopy(plan.get('correction', {}))
        if any(q in correction.get('fields', {}) for q in daily_products.QUANTITIES) and not correction.get('quantityToken'):
            correction['quantityToken'] = str(correction.get('version'))
        correction.update(fields={**correction.get('fields', {}), 'ownerIds': [target.id]},
                          ownerNames=[target.full_name or target.username], version=item.version,
                          note='运营确认负责人分配错误并转交', origin='operator_owner_transfer', userId=user.id, at=records.now().isoformat())
        
        plan.update(correction=correction, status='draft',
                    userId=user.id, origin='运营确认转交', updatedAt=records.now().isoformat())
        if not str(plan.get('text') or '').strip() or str(plan.get('text', '')).startswith('异常｜原因：'):
            plan.update(text='', kind='', deadline='')
            for field in ('reason', 'suggestedOwner', 'shipMonth', 'shopName'):
                plan.pop(field, None)
        handoff = {'fromUserId': user.id, 'toUserId': target.id, 'toName': target.full_name or target.username,
                   'byUserId': user.id, 'previousOwnerIds': current_ids or [], 'previousOwnerNames': row.get('resolvedOwners', []),
                   'at': records.now().isoformat(), 'reason': '负责人分配错误'}
        plan['lastOwnerTransfer'] = handoff
        if plan.get('exception', {}).get('status') == 'open':
            plan['exception'] = {**plan['exception'], 'status': 'resolved', 'resolution': '运营确认转交', 'resolvedBy': user.id, 'resolvedAt': handoff['at']}
        item.plan = plan
        item.updated_at = records.now()
        item.fee = retention.forecast(item.inventory.get('aged120', 0), item.inventory.get('isChild', False), plan)
        db.add(Revision(item_id=identity, version=item.version, payload={'action': 'owner_transfer', 'userId': user.id,
            'handoff': handoff, 'previousPlan': previous, 'plan': copy.deepcopy(plan)}, created_at=records.now()))
        saved_version = item.version
        db.commit()
    return {'transferred': True, 'id': identity, 'toName': handoff['toName'], 'version': saved_version,
            'batchSync': plan_sync.sync(identity, user.id)}


def _plan_rows(sku, page):
    from listing.db import get_db_engine
    with get_db_engine().connect() as conn:
        params = {'sku': sku, 'offset': (page - 1) * 20}
        total = conn.execute(text('SELECT COUNT(*) FROM erp_purchase_plans WHERE sku=:sku'), params).scalar_one()
        rows = conn.execute(text('SELECT plan_sn, creator_real_name, create_time, warehouse_name, quantity_plan, '
            'status, status_text, remark, plan_remark, synced_at FROM erp_purchase_plans '
            'WHERE sku=:sku ORDER BY create_time DESC, plan_sn DESC LIMIT 20 OFFSET :offset'), params).mappings().all()
        return int(total), [{k: v.isoformat(sep=' ') if hasattr(v, 'isoformat') else v for k, v in r.items()} for r in rows]


def purchase_plans(user, context, page=1):
    with records.SessionLocal() as db:
        row, item, _ = resolve(db, user, context)
        inv = item.inventory if item else row
        correction = item.plan.get('correction', {}) if item else {}
        basis = {'owners': correction.get('ownerNames') or inv.get('resolvedOwners', row.get('resolvedOwners', [])),
                 'basis': '运营或采购人工转交/修正' if correction.get('fields', {}).get('ownerIds') else inv.get('ownerRoutingBasis', row.get('ownerRoutingBasis', '')),
                 'evidence': inv.get('ownerRoutingEvidence', []), 'planSn': inv.get('planSn', row.get('planSn', ''))}
    try:
        total, rows = _plan_rows(row['SKU'], page)
        warning = '采购计划来自同步数据库，分配依据来自当时使用的领星快照；同步时间不同可能存在差异。'
    except Exception:
        
        rows = basis['evidence'] if page == 1 else []
        total = len(basis['evidence'])
        warning = '采购计划明细暂不可用，仅展示已保存的分配依据，不代表全部历史。'
    return {'sku': row['SKU'], 'warehouse': row['仓库'], 'name': row.get('品名', ''),
            'assignment': basis, 'total': total, 'items': rows, 'warning': warning}
