from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.sql import func

from database import Base


class TaskExecution(Base):
    """Portal-side task execution log.

    The legacy mwkj2 task monitor reads a business-db table with the same
    logical shape. This table lives in the portal main DB and is used first for
    dry-run/manual records while real schedulers stay blocked.
    """

    __tablename__ = "task_executions"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    task_name = Column(String(80), nullable=False)
    source = Column(String(20), nullable=False, default="manual")
    start_at = Column(DateTime, nullable=False, server_default=func.now())
    end_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False, default="running")
    exit_code = Column(Integer, nullable=True)
    error_msg = Column(Text, nullable=True)
    meta = Column(JSON, nullable=True)
    dry_run = Column(Boolean, nullable=False, default=True)
    triggered_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    triggered_by_name = Column(String(100), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_portal_task_time", "task_name", "start_at"),
        Index("idx_portal_task_status_time", "status", "start_at"),
        Index("idx_portal_task_start_at", "start_at"),
    )
