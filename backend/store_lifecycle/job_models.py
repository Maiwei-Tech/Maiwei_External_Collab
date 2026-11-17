"""Bounded refresh requests consumed only by the designated scheduler process."""
from uuid import uuid4
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, String, Index
from database import Base
from .expense_models import now


class ScheduleCursor(Base):
    __tablename__ = "store_lifecycle_schedule_cursors"
    task = Column(String(16), primary_key=True)
    
    profile_id = Column(String(36))
    next_source = Column(String(20))


class RefreshJob(Base):
    __tablename__ = "store_lifecycle_refresh_jobs"
    __table_args__ = (Index("ix_sl_refresh_profile_source_time", "profile_id", "source", "created_at"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), nullable=False)
    source = Column(String(20), nullable=False)
    first = Column(Date, nullable=False)
    last = Column(Date, nullable=False)
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    status = Column(String(20), nullable=False, default="QUEUED", index=True)
    result = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now, index=True)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
