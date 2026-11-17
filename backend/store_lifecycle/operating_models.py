"""Rebuildable, per-store operating read model. Never creates tables at import."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint

from database import Base


class OperatingDaily(Base):
    __tablename__ = "store_lifecycle_operating_daily"
    __table_args__ = (
        UniqueConstraint("profile_id", "date", "domain", "source_version", name="uq_sl_operating_day_version"),
        Index("ix_sl_operating_profile_date", "profile_id", "date", "domain", "is_current"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), nullable=False)
    date = Column(Date, nullable=False)
    domain = Column(String(24), nullable=False)
    source_version = Column(String(80), nullable=False)
    is_current = Column(Boolean, nullable=False, default=True)
    metrics = Column(JSON, nullable=False, default=dict)
    currency = Column(String(8))
    quality = Column(String(24), nullable=False, default="MISSING")
    coverage_status = Column(String(24), nullable=False, default="UNKNOWN")
    source = Column(String(100), nullable=False)
    scope = Column(String(40), nullable=False)
    source_as_of = Column(DateTime(timezone=True))
    synced_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    date_basis = Column(String(60), nullable=False, default="SOURCE_BUSINESS_DATE")
    timezone = Column(String(80))
    timezone_status = Column(String(24), nullable=False, default="UNVERIFIED")
    attribution_window_days = Column(Integer)
    maturity_status = Column(String(24), nullable=False, default="UNKNOWN")
    error_code = Column(String(80))


class OperatingSnapshot(Base):
    __tablename__ = "store_lifecycle_operating_snapshots"

    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), primary_key=True)
    metrics = Column(JSON, nullable=False, default=dict)
    source_as_of = Column(DateTime(timezone=True))
    synced_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    quality = Column(String(24), nullable=False, default="MISSING")
    error_code = Column(String(80))
