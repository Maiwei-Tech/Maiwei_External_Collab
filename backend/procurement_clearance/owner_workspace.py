"""Read-only owner workspace, bounded by existing assignment/batch ownership."""
from collections import defaultdict
from fastapi import HTTPException
from sqlalchemy import or_

from auth.models import User
from procurement_clearance import records, workflow
from procurement_clearance.models import ClearanceAssignment as Assignment, ClearanceConversion as Conversion, ClearanceReview as Review
from procurement_clearance.visibility import can_view_all
from procurement_clearance.role_metrics import quantity_total
from procurement_clearance import plan_sync, retention, service
from procurement_clearance.models import ClearanceLiveItem as Item


def can_edit(user, task, run):
    with records.SessionLocal() as db:
        allowed = allowed_user_ids(db, user)
    return bool((allowed is None or task.user_id in allowed) and not plan_sync.approval_locked(run))


def allowed_user_ids(db, user):
    from auth.data_scope import resolve_data_scope
    scope = resolve_data_scope(user, db)
    if scope.unrestricted:
        return None
    return {user.id} | {p.id for p in db.query(User).filter(User.is_active.is_(True)) if scope.allows_person(p.full_name)}


def allowed_query(db, user):
    query = db.query(Assignment).join(Conversion, Conversion.id == Assignment.conversion_id)
    allowed = allowed_user_ids(db, user)
    if allowed is not None:
        query = query.filter(Assignment.user_id.in_(allowed))
    return query


def category(task):
    if task['status'] == 'finalized':
        return 'finalized'
    if task['openFeedbackCount']:
        return 'feedback'
    return 'submitted' if task['status'] == 'submitted' else 'pending'


def workspace(user, owner_id=None, state='', q='', page=1):
    if state not in {'', 'pending', 'feedback', 'submitted', 'finalized'}:
        raise HTTPException(422, '任务状态不支持')
    with records.SessionLocal() as db:
        from auth.data_scope import resolve_data_scope
        scope = resolve_data_scope(user, db)
        found = allowed_query(db, user).order_by(Assignment.created_at.desc(), Assignment.id).all()
        owners = {p.id: p.full_name or p.username for p in db.query(User).filter(User.id.in_({t.user_id for t in found})).all()}
        items, unique, waiting = [], {}, set()
        counts = dict(total=0, pending=0, feedback=0, submitted=0, finalized=0)
        reviews = {(r.conversion_id, r.file_key): r for r in db.query(Review).filter(Review.conversion_id.in_({t.conversion_id for t in found})).all()}
        runs = {r.id: r for r in db.query(Conversion).filter(Conversion.id.in_({t.conversion_id for t in found})).all()}
        owner_groups = defaultdict(set)
        for task in found:
            review = reviews.get((task.conversion_id, task.file_key))
            if review is None:
                continue
            rows = workflow.scoped_rows(task, review.payload)
            owner_groups[task.user_id].update(str(r.get("组别") or "").strip() for r in rows if r.get("组别"))
            if owner_id is not None and task.user_id != owner_id:
                continue
            if q and q.casefold() not in (' '.join([task.group_name, owners.get(task.user_id, ''), runs[task.conversion_id].inventory_name or ''] + [str(r.get(k) or '') for r in rows for k in ('SKU', '品名')])).casefold():
                continue
            item = workflow.task_out(task, review.payload, owners.get(task.user_id, '账号已移除'), review.status == 'finalized')
            item.update(groups=sorted({str(r.get('组别') or '').strip() for r in rows if r.get('组别')}), category=category(item), batchName=runs[task.conversion_id].inventory_name,
                        canEdit=can_edit(user, task, runs[task.conversion_id]), updatedAt=task.updated_at.isoformat())
            counts['total'] += 1
            counts[item['category']] += 1
            for row in rows:
                key = (task.conversion_id, task.file_key, row['rowId'])
                unique[key] = row
                if item['category'] in {'pending', 'feedback'} and not str(row.get('运营方案') or '').strip():
                    waiting.add(key)
            if not state or item['category'] == state:
                items.append(item)
        counts.update(products=len(unique), waitingRows=len(waiting),
                      aged120=quantity_total(r.get('120天以上库存') for r in unique.values()))
        return dict(ownerScope={'kind': scope.kind, 'label': '全部负责人' if scope.unrestricted else '本人及组内成员' if scope.kind == 'team' else '仅本人'},
                    owners=[dict(id=uid, name=name, groups=sorted(owner_groups[uid])) for uid, name in sorted(owners.items(), key=lambda v: v[1])],
                    summary=counts, total=len(items), items=items[(page-1)*10:page*10])


def detail(user, task_id):
    with records.SessionLocal() as db:
        task = allowed_query(db, user).filter(Assignment.id == task_id).one_or_none()
        if task is None:
            raise HTTPException(404, '任务不存在或无查看权限')
        review = db.get(Review, (task.conversion_id, task.file_key))
        if review is None:
            raise HTTPException(404, '任务已撤回')
        result = workflow.task_out(task, review.payload, locked=review.status == 'finalized')
        rows = workflow.scoped_rows(task, review.payload)
        for row in rows:
            current = db.get(Item, plan_sync.row_key(row)) if retention.installed(db) else None
            row['dailyVersion'] = current.version if current else 0
        result.update(rows=rows, version=task.version, canSubmit=task.user_id == user.id and review.status == "assigned" and task.status != "submitted", canEdit=can_edit(user, task, db.get(Conversion, task.conversion_id)))
        return result


def save_row(user, task_id, version, row_id, plan_version, text, deadline):
    from sqlalchemy import select
    with records.SessionLocal() as db:
        task = allowed_query(db, user).filter(Assignment.id == task_id).one_or_none()
        if not task:
            raise HTTPException(404, '任务不存在或无处理权限')
        run = db.execute(select(Conversion).where(Conversion.id == task.conversion_id).with_for_update()).scalar_one()
        review = db.execute(select(Review).where(Review.conversion_id == task.conversion_id, Review.file_key == task.file_key).with_for_update()).scalar_one()
        db.refresh(task)
        if not can_edit(user, task, run):
            raise HTTPException(409, '审批已经发起，不能替换审批附件；请由采购处理原审批后再修改批次')
        if task.version != version:
            raise HTTPException(409, '任务已更新，请刷新明细')
        row = next((r for r in workflow.scoped_rows(task, review.payload) if r['rowId'] == row_id), None)
        if not row:
            raise HTTPException(404, '商品不在当前任务范围')
        retention.require_schema(db)
        identity = plan_sync.row_key(row)
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item:
            item = Item(id=identity, warehouse=row.get('仓库', ''), sku=row['SKU'], active=0,
                        inventory={'sku': row['SKU'], 'warehouse': row.get('仓库', ''), 'aged120': row.get('120天以上库存', 0), 'isChild': bool(row.get('isChild')),
                                   'stock': row.get('在仓库存', 0), 'name': row.get('品名', '')},
                        version=0, plan={}, fee={}, updated_at=records.now())
            db.add(item)
        if item.version != plan_version:
            raise HTTPException(409, '日常方案已被修改，请刷新明细后核对')
        retention.revise(db, item, user.id, text, '' if service.is_disposal_plan(text) else deadline, '运营工作台待办')
        db.commit()
    plan_sync.sync(identity, user.id)
    return detail(user, task_id)
