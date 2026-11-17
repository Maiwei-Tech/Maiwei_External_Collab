"""Portal-owned source cursors and identity ledger; installed by migration 160 only."""
from sqlalchemy import Column, String, Integer, Boolean, Date, DateTime, JSON, ForeignKey, UniqueConstraint
from database import Base
from .models import uid, utcnow


class EventSyncState(Base):
    __tablename__ = 'store_lifecycle_event_sync_states'
    __table_args__ = (UniqueConstraint('profile_id', 'domain', name='uq_sl_event_sync_domain'),)
    id = Column(String(36), primary_key=True, default=uid)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'), nullable=False, index=True)
    domain = Column(String(40), nullable=False)
    first = Column(Date, nullable=False)
    last = Column(Date, nullable=False)
    cursor = Column(JSON, nullable=False, default=dict)
    baseline_complete = Column(Boolean, nullable=False, default=False)
    status = Column(String(30), nullable=False, default='PENDING')
    error_code = Column(String(80))
    last_success_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class EventSourceRecord(Base):
    __tablename__ = 'store_lifecycle_event_source_records'
    __table_args__ = (UniqueConstraint('profile_id', 'source', 'source_key', name='uq_sl_event_source_record'),)
    id = Column(String(36), primary_key=True, default=uid)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'), nullable=False, index=True)
    source = Column(String(40), nullable=False)
    source_key = Column(String(64), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    current_event_id = Column(String(36), ForeignKey('store_lifecycle_events.id', ondelete='RESTRICT'), nullable=False)
    baseline = Column(Boolean, nullable=False, default=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
