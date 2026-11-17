"""Version-specific receipt and feedback, backed by the existing immutable event log.

The publish event records the 24-hour automatic-confirmation rule. Its deadline is
the effective confirmation time when no earlier manual receipt exists, even if no
scheduler or browser runs at that instant. Reads never manufacture feedback/events.
"""
from datetime import datetime

from monthly_targets.models import MonthlyTarget, TargetEvent
from monthly_targets.service import fail


def timestamp(value):
    
    return value.isoformat() + '+08:00' if value else None


def is_target_locked(row):
    return row.get('formal') is not None and (row.get('confirmation') or {}).get('state') in (
        'confirmed', 'automatic', 'default_confirmed')


def default_confirm_month(db, month, reason, now=None):
    """Explicit, audited system operation; never run during startup or a GET."""
    from monthly_targets.domain import month_start
    from monthly_targets.service import lock_period
    from monthly_targets.todo_bridge import sync_confirmation_todo

    month_start(month)
    if not reason.strip():
        fail(422, '默认确认必须记录业务依据')
    lock_period(db, month)
    previous = db.query(TargetEvent).filter_by(month=month, action='confirmation_policy').first()
    if previous:
        return previous
    rows = db.query(MonthlyTarget).filter_by(month=month).order_by(MonthlyTarget.id).with_for_update().all()
    policy = TargetEvent(month=month, target_id=None, actor_id=0, action='confirmation_policy',
        payload=dict(mode='default_confirmed', reason=reason.strip(), source='explicit_user_instruction'),
        created_at=now or datetime.now())
    db.add(policy)
    db.flush()
    for row in rows:
        sync_confirmation_todo(db, row, now=policy.created_at)
    return policy


def confirmation_views(db, month, rows, actor_id, now=None):
    targets = {row['id']: row for row in rows if row.get('id') and row.get('formal') is not None}
    if not targets:
        return {}
    events = db.query(TargetEvent).filter(TargetEvent.month == month,
        TargetEvent.target_id.in_(targets),
        TargetEvent.action.in_(['publish', 'confirm_target', 'target_feedback'])).order_by(TargetEvent.id).all()
    policy = db.query(TargetEvent).filter_by(month=month, action='confirmation_policy').order_by(TargetEvent.id.desc()).first()
    default = policy is not None and policy.payload.get('mode') == 'default_confirmed'
    now = now or datetime.now()
    publications, receipts, feedback = {}, {}, {}
    for entry in events:
        if entry.action == 'publish':
            publications[entry.target_id] = entry
        else:
            publication_id = entry.payload.get('publication_id')
            if entry.action == 'confirm_target':
                receipts.setdefault(publication_id, entry)
            feedback[publication_id] = entry
    result = {}
    for target_id, publication in publications.items():
        target = targets[target_id]
        rule = publication.payload.get('confirmation')
        if rule and 'published_at' in target and target['published_at'] != rule['published_at']:
            continue  
        if 'version' in target and publication.payload.get('version', 0) > target['version']:
            continue
        
        
        due = datetime.fromisoformat(rule['due_at']) if rule else None
        published_value = rule['published_at'] if rule else target.get('published_at')
        published = datetime.fromisoformat(published_value) if published_value else publication.created_at
        receipt = receipts.get(publication.id)
        reply = feedback.get(publication.id)
        manual = receipt is not None and (due is None or receipt.created_at < due)
        state = 'confirmed' if manual else 'default_confirmed' if default else 'automatic' if due is not None and now >= due else 'pending'
        confirmed_at = (receipt.created_at if manual else max(policy.created_at, published) if default
                        else due if state == 'automatic' else None)
        result[target_id] = dict(publication_id=publication.id,
            published_at=timestamp(published), due_at=timestamp(due), legacy=rule is None,
            state=state, confirmed_at=timestamp(confirmed_at),
            feedback=reply.payload['feedback'] if reply else '', feedback_at=timestamp(reply.created_at) if reply else None,
            feedback_version=reply.id if reply else 0, can_confirm=targets[target_id]['user_id'] == actor_id)
    return result


def submit_confirmation(db, user, month, body, visible_ids, now=None):
    row = db.query(MonthlyTarget).filter_by(id=body.target_id).populate_existing().with_for_update().one_or_none()
    if row is None or row.month != month or row.id not in visible_ids or row.user_id != user.id:
        fail(403, '只能由运营本人确认权限范围内的目标并反馈')
    now = now or datetime.now()
    snapshot = dict(id=row.id, user_id=row.user_id, formal=row.formal, version=row.version,
                    published_at=row.published_at.isoformat() if row.published_at else None)
    current = confirmation_views(db, month, [snapshot], user.id, now).get(row.id)
    if current is None or current['publication_id'] != body.publication_id:
        fail(409, '目标已重新下发或尚未下发，请刷新核对最新目标')
    if current['feedback'] == body.feedback:
        return current  
    if current['feedback_version'] != body.feedback_version:
        fail(409, '反馈已更新，请刷新核对后再提交')
    action = 'confirm_target' if current['state'] == 'pending' else 'target_feedback'
    db.add(TargetEvent(month=month, target_id=row.id, actor_id=user.id, action=action,
        payload=dict(publication_id=body.publication_id, feedback=body.feedback), created_at=now))
    db.flush()
    from monthly_targets.todo_bridge import sync_confirmation_todo
    sync_confirmation_todo(db, row, now=now)
    return confirmation_views(db, month, [snapshot], user.id, now)[row.id]
