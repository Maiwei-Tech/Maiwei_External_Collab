"""Per-store detail read models. Deployment migrations exclusively own DDL."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from database import Base


class StoreDetailSnapshot(Base):
    __tablename__ = "store_lifecycle_detail_snapshots"

    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), primary_key=True)
    domain = Column(String(30), primary_key=True)
    source = Column(String(100), nullable=False)
    scope = Column(String(500), nullable=False)
    period_from = Column(Date)
    period_to = Column(Date)
    summary = Column(JSON, nullable=False, default=dict)
    quality = Column(String(24), nullable=False, default="MISSING")
    error_code = Column(String(80))
    record_count = Column(Integer, nullable=False, default=0)
    source_as_of = Column(DateTime(timezone=True))
    synced_at = Column(DateTime(timezone=True))
    attempted_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class StoreDetailRow(Base):
    __tablename__ = "store_lifecycle_detail_rows"
    __table_args__ = (
        UniqueConstraint("profile_id", "domain", "record_key", name="uq_sl_detail_source_row"),
        Index("ix_sl_detail_page", "profile_id", "domain", "record_date", "id"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), nullable=False)
    domain = Column(String(30), nullable=False)
    record_key = Column(String(160), nullable=False)
    record_date = Column(Date)
    payload = Column(JSON, nullable=False, default=dict)
