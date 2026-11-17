"""Portal-only confirmation tasks. Caller holds the target lock and commits once.

No cards or external messages are sent. Publication IDs provide stable deduplication;
the generic Todo API cannot complete these tasks instead of the business workflow.
"""
from datetime import datetime
from hashlib import sha256
from urllib.parse import urlencode

from auth.models import User
from monthly_targets.models import MonthlyTarget
from todo.models import Todo, TodoDispatch

SOURCE = 'system:monthly_targets'


def sync_confirmation_todo(db, row, now=None):
    from monthly_targets.confirmation import confirmation_views
    from monthly_targets.service import fail

    now = now or datetime.now()
    current = confirmation_views(db, row.month, [dict(id=row.id, user_id=row.user_id,
        formal=row.formal, version=row.version,
        published_at=row.published_at.isoformat() if row.published_at else None)], 0, now).get(row.id)
    external = f'mt:{row.id}:p:{current["publication_id"]}' if current else None
    dispatches = db.query(TodoDispatch).filter(TodoDispatch.source_key == SOURCE,
        TodoDispatch.external_id.startswith(f'mt:{row.id}:')).all()
    pending = current and current['state'] == 'pending' and current['due_at']
    for dispatch in dispatches:
        task = db.query(Todo).filter_by(id=dispatch.todo_id).populate_existing().with_for_update().one_or_none()
        if task and task.status == 'pending' and (not pending or dispatch.external_id != external):
            task.status = 'done'
            task.completed_at = (datetime.fromisoformat(current['confirmed_at']).replace(tzinfo=None)
                                 if current and current['confirmed_at'] else now)
    if not pending or any(item.external_id == external for item in dispatches):
        db.flush()
        return
    if not db.query(User.id).filter(User.id == row.user_id, User.is_active.is_(True)).first():
        fail(422, '目标运营账号已停用，不能生成确认待办，请先核对人员')
    due_at = datetime.fromisoformat(current['due_at']).replace(tzinfo=None)
    title = f'{row.month}月度目标确认 · {row.site}'
    path = '/mwkj2-app/monthly-targets.html?' + urlencode(dict(
        mode='operator', month=row.month, operator=row.name, target_id=row.id))
    task = Todo(user_id=row.user_id, title=title,
        description=f'正式目标 ¥{row.formal:,.2f}；请于{due_at:%Y-%m-%d %H:%M}前确认并填写反馈，超时自动确认。反馈可在负责人看板查看。',
        due_at=due_at, priority='high', status='pending')
    db.add(task)
    db.flush()
    db.add(TodoDispatch(todo_id=task.id, assignee_id=row.user_id, created_by_id=None,
        source_key=SOURCE, external_id=external, source_name='月度目标确认', source_url=path,
        title=title, request_hash=sha256(f'{external}:{row.user_id}'.encode()).hexdigest(),
        notification_status='skipped', notification_error='仅门户待办，不发送外部通知'))
    db.flush()


def close_due_confirmations(db, now=None, limit=200):
    """Bounded scheduler maintenance; target → Todo lock order matches publish/receipt."""
    now = now or datetime.now()
    tasks = db.query(TodoDispatch.external_id).join(Todo, Todo.id == TodoDispatch.todo_id).filter(
        TodoDispatch.source_key == SOURCE, Todo.status == 'pending', Todo.due_at <= now
    ).order_by(Todo.due_at, Todo.id).limit(limit).all()
    ids = sorted({int(item.external_id.split(':')[1]) for item in tasks})
    for target_id in ids:
        row = db.query(MonthlyTarget).filter_by(id=target_id).populate_existing().with_for_update().one_or_none()
        if row:
            sync_confirmation_todo(db, row, now)
    return len(tasks)


def maintain_confirmation_todos():
    from database import SessionLocal
    with SessionLocal() as db:
        close_due_confirmations(db)
        db.commit()
