"""Project current shared plans into mutable batches, retaining all approval evidence."""
import copy

from sqlalchemy import select
from procurement_clearance import records, retention, workflow
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review, ClearanceLiveItem as Item


def approval_locked(run):
    return any(s.get('instanceCode') or s.get('status') in {'uploading', 'sending', 'unknown'}
               for s in (run.summary or {}).get('approvals', {}).values())


def row_key(row):
    return retention.key(row.get('仓库', ''), str(row.get('SKU') or ''))


def sync(identity, uid):
    """Short second transaction; reads latest plan under locks, safe to retry after save."""
    updated, blocked = [], []
    with records.SessionLocal() as db:
        candidates = sorted({r.conversion_id for r in db.query(Review).all()
                             if any(row_key(row) == identity for rows in r.payload.get('sheets', {}).values() for row in rows)})
    
    for rid in candidates:
        with records.SessionLocal() as db:
            run = db.execute(select(Conversion).where(Conversion.id == rid).with_for_update()).scalar_one_or_none()
            if not run or run.status != 'succeeded':
                continue
            if approval_locked(run):
                blocked.append(rid)
                continue
            reviews = db.execute(select(Review).where(Review.conversion_id == rid).order_by(Review.file_key).with_for_update()).scalars().all()
            item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
            if not item:
                continue
            changed = []
            for review in reviews:
                payload = copy.deepcopy(review.payload)
                original_ids = {r['rowId'] for rows in payload.get('sheets', {}).values() for r in rows if row_key(r) == identity}
                ids = set()
                edited_ids = set()
                correction = item.plan.get('correction')
                old_correction = any(r.get('correctionVersion') for rows in payload.get('sheets', {}).values() for r in rows if row_key(r) == identity)
                if correction and any(row_key(r) == identity and r.get('correctionVersion') != correction['version'] for rows in payload.get('sheets', {}).values() for r in rows):
                    from procurement_clearance.daily_products import apply_sheets
                    payload.setdefault('beforeProductCorrections', {}).setdefault(identity,
                        {sheet: [copy.deepcopy(r) for r in rows if row_key(r) == identity] for sheet, rows in payload['sheets'].items()})
                    payload['sheets'] = apply_sheets(payload['sheets'], {identity: correction})
                    ids.update(r['rowId'] for rows in payload['sheets'].values() for r in rows if row_key(r) == identity)
                    edited_ids.update(ids)
                elif old_correction and not correction:
                    originals = payload.get('beforeProductCorrections', {}).pop(identity, None)
                    if not originals:
                        originals = {}
                        for sheet, rows in payload['sheets'].items():
                            for row in rows:
                                if row_key(row) == identity and row.get('beforeProductCorrection'):
                                    originals.setdefault(row.get('beforeProductCorrectionSheet', sheet), []).append(row['beforeProductCorrection'])
                    if originals:
                        for sheet in payload['sheets']:
                            payload['sheets'][sheet] = [r for r in payload['sheets'][sheet] if row_key(r) != identity] + originals.get(sheet, [])
                        ids.update(r['rowId'] for rows in originals.values() for r in rows)
                        edited_ids.update(ids)
                for rows in payload.get('sheets', {}).values():
                    for row in rows:
                        if row_key(row) != identity:
                            continue
                        values = dict(运营方案=item.plan.get('text', ''), extensionDeadline=item.plan.get('deadline', ''),
                                      ledgerId=identity, ledgerVersion=item.version,
                                      planChoice={k: v for k, v in item.plan.items() if k != 'correction'},
                                      planException=item.plan.get('exception'))
                        if all(row.get(k) == v for k, v in values.items()):
                            continue
                        if any(row.get(k, '') != values[k] for k in ('运营方案', 'extensionDeadline')):
                            edited_ids.add(row['rowId'])
                        row.update(values)
                        ids.add(row['rowId'])
                if ids:
                    resolve_transferred_feedback(payload, original_ids | ids, item.plan.get('lastOwnerTransfer'))
                    if (correction or old_correction) and review.status in {'assigned', 'finalized'}:
                        reconcile_assignments(db, review, payload)
                    workflow.audit(payload, uid, f'日常方案覆盖批次，当前方案版本{item.version}')
                    review.payload = payload
                    review.version += 1
                    review.updated_at = records.now()
                    changed.append(review.file_key)
                    for task in workflow.tasks(db, rid, review.file_key):
                        if not any(r['rowId'] in ids for r in workflow.scoped_rows(task, payload)):
                            continue
                        task.version += 1
                        if any(r['rowId'] in edited_ids for r in workflow.scoped_rows(task, payload)):
                            task.status = 'draft'
                        task.updated_at = records.now()
            if not changed:
                continue
            summary = copy.deepcopy(run.summary)
            if summary.get('journeyStep') == 4 or summary.get('disposal'):
                previous = summary.pop('disposal', None)
                if previous:
                    summary.setdefault('disposalHistory', []).append(previous)
                summary.pop('extensionPeriod', None)
                if summary.get('approvals'):
                    summary.setdefault('approvalHistory', []).append(summary.pop('approvals'))
                summary['journeyStep'] = 3
                for review in reviews:
                    if review.status == 'finalized':
                        review.status = 'assigned'
                        if review.file_key not in changed:
                            review.version += 1
            summary['latestDailyPlanSync'] = {'at': records.now().isoformat(), 'userId': uid, 'itemId': identity, 'version': item.version}
            run.summary = summary
            updated.append(rid)
            db.commit()
    return {'updatedBatches': updated, 'blockedBatches': blocked}


def resolve_transferred_feedback(payload, row_ids, handoff):
    """Close only feedback covered by an explicit handoff; retain other rows."""
    if not handoff:
        return
    import uuid
    rows = {r['rowId']: r for values in payload['sheets'].values() for r in values}
    closed = []
    for feedback in payload.get('assignmentFeedback', []):
        selected = set(feedback['rowIds']).intersection(row_ids)
        if feedback['status'] != 'open' or not selected or feedback.get('createdAt', '') > handoff['at']:
            continue
        resolved = {**copy.deepcopy(feedback), 'rowIds': sorted(selected),
                    'skus': [rows[r]['SKU'] for r in sorted(selected) if r in rows],
                    'status': 'reassigned', 'targetId': handoff['toUserId'], 'targetName': handoff['toName'],
                    'resolution': '运营确认负责人错误并直接转交', 'resolvedAt': handoff['at']}
        remaining = set(feedback['rowIds']) - selected
        if remaining:
            feedback['beforeTransferRowIds'] = list(feedback['rowIds'])
            feedback['rowIds'] = sorted(remaining)
            feedback['skus'] = [rows[r]['SKU'] for r in sorted(remaining) if r in rows]
            resolved['id'] = str(uuid.uuid4())
            closed.append(resolved)
        else:
            feedback.update(resolved)
    payload.setdefault('assignmentFeedback', []).extend(closed)


def reconcile_assignments(db, review, payload):
    """Update shared assignments without emitting external messages."""
    import uuid
    from procurement_clearance.models import ClearanceAssignment as Assignment
    people = workflow.routed_members(db, review.file_key, payload)
    
    
    if payload.get('assignmentRule') == 'department_v1' and any(r.get('assignedOwnerIds') for rows in payload['sheets'].values() for r in rows):
        for person in people:
            person.setdefault('rowIds', [r['rowId'] for rows in payload['sheets'].values() for r in rows
                                         if not r.get('assignedOwnerIds') and r.get('组别') == person['group']])
        payload['assignmentRule'] = 'manual_test_override_v1'
    workflow.set_scopes(payload, people)
    desired = {(p['group'], uid) for p in people for uid in p['userIds']}
    existing = {(t.group_name, t.user_id): t for t in workflow.tasks(db, review.conversion_id, review.file_key)}
    for key, task in existing.items():
        if key not in desired: db.delete(task)
    for group, uid in desired - existing.keys():
        db.add(Assignment(id=str(uuid.uuid4()), conversion_id=review.conversion_id, file_key=review.file_key,
            group_name=group, user_id=uid, owner_id=review.owner_id, status='draft', version=1,
            notification='disabled', notification_note='采购修正重新分配，未发送外部提醒',
            created_at=records.now(), updated_at=records.now()))
    db.flush()
