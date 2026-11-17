from datetime import datetime, timedelta
from typing import List

from sqlalchemy.orm import Session

from auth.models import User
from todo.models import Todo
from todo.schemas import TodoNotification


def build_todo_notifications(db: Session, user: User) -> List[TodoNotification]:
    now = datetime.now()
    horizon = now + timedelta(hours=1)
    rows = (
        db.query(Todo)
        .filter(Todo.user_id == user.id, Todo.status == "pending", Todo.due_at.isnot(None))
        .filter(Todo.due_at <= horizon)
        .order_by(Todo.due_at.asc())
        .all()
    )
    out: List[TodoNotification] = []
    for todo in rows:
        delta_min = int((todo.due_at - now).total_seconds() // 60)
        out.append(
            TodoNotification(
                id=todo.id,
                title=todo.title,
                due_at=todo.due_at,
                priority=todo.priority,
                is_overdue=todo.due_at < now,
                minutes_until_due=delta_min,
            )
        )
    return out
