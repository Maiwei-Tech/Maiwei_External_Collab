"""加急关注范围与通知账本；不改变原实物、数量或加急完成规则。"""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from database import Base

PK = BigInteger().with_variant(Integer, "sqlite")
DATA = JSON().with_variant(JSONB, "postgresql")


class WarehouseUrgencyProgressWatch(Base):
    __tablename__ = "warehouse_urgency_progress_watches"
    __table_args__ = (UniqueConstraint("source_kind", "source_id", name="uq_urgency_progress_watch_source"),)
    id = Column(PK, primary_key=True, autoincrement=True)
    source_kind = Column(String(12), nullable=False)
    source_id = Column(BigInteger, nullable=False)
    scope_json = Column(DATA, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class WarehouseUrgencyProgressNotice(Base):
    __tablename__ = "warehouse_urgency_progress_notices"
    __table_args__ = (
        UniqueConstraint("source_kind", "source_id", "event_key", name="uq_urgency_progress_notice_event"),
        Index("ix_urgency_progress_notice_source_time", "source_kind", "source_id", "id"),
        Index("ix_urgency_progress_notice_queue", "state", "id"),
        Index("ix_urgency_progress_notice_entity", "entity_kind", "entity_id"),
    )
    id = Column(PK, primary_key=True, autoincrement=True)
    source_kind = Column(String(12), nullable=False)
    source_id = Column(BigInteger, nullable=False)
    event_key = Column(String(160), nullable=False)
    entity_kind = Column(String(16), nullable=False)
    entity_id = Column(BigInteger, nullable=False)
    stage = Column(String(24), nullable=False)
    recipient_id = Column(BigInteger, nullable=False)
    recipient_name = Column(String(120), nullable=False)
    snapshot_json = Column(DATA, nullable=False)
    happened_at = Column(DateTime, nullable=False)
    state = Column(String(16), nullable=False, default="queued")
    version = Column(Integer, nullable=False, default=0)
    delivery_uuid = Column(String(36), nullable=False, default=lambda: str(uuid4()))
    claimed_at = Column(DateTime)
    delivered_at = Column(DateTime)
    message_id = Column(String(120))
    result_hint = Column(String(240))
