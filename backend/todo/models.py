from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey, Index, LargeBinary, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.orm import deferred, relationship
from sqlalchemy.sql import func
from database import Base


class TodoList(Base):
    """用户自定义的清单(如 Personal / Work),严格按 user_id 隔离。"""
    __tablename__ = 'todo_lists'

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'),
                     nullable=False, index=True)
    name = Column(String(80), nullable=False)
    icon = Column(String(40), nullable=True)   
    color = Column(String(16), nullable=True)  
    sort_order = Column(Integer, default=0, nullable=False)  
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index('idx_user_sort', 'user_id', 'sort_order'),
    )


class Todo(Base):
    """个人 TODO,严格按 user_id 隔离。"""
    __tablename__ = 'todos'

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'),
                     nullable=False, index=True)
    
    list_id = Column(Integer, ForeignKey('todo_lists.id', ondelete='SET NULL'),
                     nullable=True, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    due_at = Column(DateTime, nullable=True, index=True)
    priority = Column(String(10), default='normal', nullable=False)  
    status = Column(String(10), default='pending', nullable=False)   
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    
    subtasks = relationship(
        "Subtask",
        backref="todo",
        cascade="all, delete-orphan",
        order_by="Subtask.sort_order, Subtask.id",
    )
    attachments = relationship(
        "TodoAttachment", cascade="all, delete-orphan", order_by="TodoAttachment.created_at, TodoAttachment.id",
    )
    dispatch = relationship("TodoDispatch", back_populates="todo", uselist=False)

    @property
    def workflow(self):
        if self.dispatch and self.dispatch.source_key == 'system:supply_chain_reference':
            review_id = int(self.dispatch.external_id.split(':')[1])
            return {'module': 'supply_chain_reference', 'entity_id': review_id,
                    'path': f'/supply-chain-reference-review/index?review={review_id}'}
        if self.dispatch and self.dispatch.source_key == 'system:monthly_targets':
            target_id = int(self.dispatch.external_id.split(':')[1])
            return {'module': 'monthly_targets', 'entity_id': target_id,
                    'path': self.dispatch.source_url}
        if self.dispatch and self.dispatch.source_key == 'system:digital_work':
            demand_id = int(self.dispatch.external_id.split(':')[1])
            return {'module': 'digital_work', 'entity_id': demand_id,
                    'path': f'/digital-work/index?demand={demand_id}&view=inbox'}
        return None

    __table_args__ = (
        Index('idx_user_due', 'user_id', 'due_at'),
        Index('idx_user_status', 'user_id', 'status'),
    )


class Subtask(Base):
    """子任务 — 简单 title + completed,挂在 Todo 下。

    独立表而不复用 Todo.parent_id 自引用,因为 subtask 字段窄(没 due_at /
    priority / list_id),独立表 schema 更紧凑,GET /api/todos 不会被污染。
    """
    __tablename__ = 'todo_subtasks'

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    todo_id = Column(Integer, ForeignKey('todos.id', ondelete='CASCADE'),
                     nullable=False, index=True)
    title = Column(String(200), nullable=False)
    completed = Column(Boolean, default=False, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index('idx_todo_sort', 'todo_id', 'sort_order'),
    )


class TodoDispatch(Base):
    """仅记录外部推送/人工指派；删除待办后保留幂等凭据，防止重试重新建单。"""
    __tablename__ = 'todo_dispatches'

    id = Column(Integer, primary_key=True, autoincrement=True)
    todo_id = Column(Integer, ForeignKey('todos.id', ondelete='SET NULL'), unique=True)
    assignee_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), index=True)
    source_key = Column(String(80), nullable=False)
    external_id = Column(String(128), nullable=False)
    source_name = Column(String(100), nullable=False)
    source_url = Column(Text)
    title = Column(String(200), nullable=False)
    request_hash = Column(String(64), nullable=False)
    notification_status = Column(String(20), nullable=False, default='pending')
    notification_error = Column(String(300))
    message_id = Column(String(100))
    notification_started_at = Column(DateTime)
    notified_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    todo = relationship('Todo', back_populates='dispatch')
    assignee = relationship('User', foreign_keys=[assignee_id])
    __table_args__ = (
        UniqueConstraint('source_key', 'external_id', name='uq_todo_dispatch_source_external'),
    )


class TodoAttachment(Base):
    """小型附件存主库，正文延迟加载；无公开静态地址，暂存文件只能由上传方绑定。"""
    __tablename__ = 'todo_attachments'

    id = Column(String(32), primary_key=True)
    todo_id = Column(Integer, ForeignKey('todos.id', ondelete='CASCADE'), index=True)
    owner_key = Column(String(80), nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    media_type = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    content = deferred(Column(LargeBinary().with_variant(LONGBLOB(), 'mysql'), nullable=False))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
