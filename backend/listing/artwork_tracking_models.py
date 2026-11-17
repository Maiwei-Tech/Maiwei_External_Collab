"""Tracking annotations and historical records, never a performance ledger."""
from sqlalchemy import Column, DateTime, Integer, JSON, String

from database import Base


class ArtworkTrackingRecord(Base):
    __tablename__ = "listing_artwork_tracking_records"

    source_key = Column(String(200), primary_key=True)
    history_fingerprint = Column(String(64), unique=True, nullable=True)
    data = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    audit = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
