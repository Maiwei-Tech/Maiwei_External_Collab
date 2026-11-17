"""加急跟进分工；与原实物作业身份分开，历史不回填。"""
from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from database import Base

_PK = BigInteger().with_variant(Integer, "sqlite")
_JSON = JSON().with_variant(JSONB, "postgresql")


class WarehouseUrgencyAssignment(Base):
    __tablename__ = "warehouse_urgency_assignments"
    __table_args__ = (
        UniqueConstraint("source_kind", "source_id", name="uq_warehouse_urgency_assignment_source"),
        Index("ix_warehouse_urgency_assignment_owner_updated", "assignee_id", "updated_at"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)
    source_kind = Column(String(12), nullable=False)
    source_id = Column(BigInteger, nullable=False)
    assignee_id = Column(BigInteger)
    assignee_name = Column(String(120))
    assigned_by = Column(BigInteger)
    assigned_by_name = Column(String(120))
    assigned_at = Column(DateTime)
    accepted_at = Column(DateTime)
    version = Column(Integer, nullable=False, default=1)
    notification_id = Column(Integer)
    notification_state = Column(String(16))
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)


class WarehouseUrgencyAssignmentEvent(Base):
    __tablename__ = "warehouse_urgency_assignment_events"
    __table_args__ = (
        Index("ix_warehouse_urgency_event_assignment_time", "assignment_id", "recorded_at"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    assignment_id = Column(BigInteger)
    source_kind = Column(String(12))
    source_id = Column(BigInteger)
    action = Column(String(24), nullable=False)
    actor_id = Column(BigInteger, nullable=False, index=True)
    actor_name = Column(String(120), nullable=False)
    recorded_at = Column(DateTime, nullable=False, default=datetime.now)
    payload_json = Column(_JSON, nullable=False)
    before_json = Column(_JSON)
    after_json = Column(_JSON)
    
    receipt_json = Column(_JSON)
