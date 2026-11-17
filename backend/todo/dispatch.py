"""先原子保存待办/附件/幂等记录，再尝试通知；通知失败不撤销待办。"""
from datetime import datetime
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from todo.attachments import bind
from todo.models import Todo, TodoDispatch


def create_dispatch(db, payload, recipient, source_key, source_name, creator_id=None):
    data = payload.model_dump(mode='json', exclude={'assignee_user_id', 'assignee_username'})
    data['assignee_user_id'] = recipient.id
    fingerprint = sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    existing = db.query(TodoDispatch).filter_by(source_key=source_key, external_id=payload.external_id).first()
    if existing:
        return duplicate(existing, fingerprint), False
    todo = Todo(user_id=recipient.id, title=payload.title, description=payload.description,
                due_at=payload.due_at, priority=payload.priority, status='pending')
    db.add(todo)
    db.flush()
    row = TodoDispatch(todo_id=todo.id, assignee_id=recipient.id, created_by_id=creator_id,
        source_key=source_key, external_id=payload.external_id, source_name=source_name,
        source_url=payload.source_url, title=payload.title, request_hash=fingerprint,
        notification_status='pending', created_at=datetime.now())
    db.add(row)
    try:
        
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.query(TodoDispatch).filter_by(source_key=source_key, external_id=payload.external_id).first()
        if existing is None:
            raise
        return duplicate(existing, fingerprint), False
    bind(db, todo, payload.attachment_ids, source_key)
    db.commit()
    return row, True


def duplicate(row, fingerprint):
    if row.request_hash != fingerprint:
        raise HTTPException(409, '该业务编号已用于不同内容，请查询原待办；新事项请使用新的external_id')
    return row


def dispatch_query(db):
    return db.query(TodoDispatch).options(
        selectinload(TodoDispatch.assignee),
        selectinload(TodoDispatch.todo).selectinload(Todo.attachments),
        selectinload(TodoDispatch.todo).selectinload(Todo.subtasks),
        selectinload(TodoDispatch.todo).selectinload(Todo.dispatch),
    )


def result(row, created=False):
    from todo.schemas import TodoOut
    return {
        'id': row.id, 'todo_id': row.todo_id, 'external_id': row.external_id, 'created': created,
        'title': row.title, 'assignee_user_id': row.assignee_id,
        'assignee_name': row.assignee.full_name or row.assignee.username,
        'source_name': row.source_name, 'created_at': row.created_at,
        'status': row.todo.status if row.todo else 'deleted',
        'notification_status': row.notification_status, 'notification_error': row.notification_error,
        'notified_at': row.notified_at,
        'todo': TodoOut.model_validate(row.todo).model_dump(mode='json') if row.todo else None,
    }
