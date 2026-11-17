"""Immutable, evidence-backed coverage attestations for specific cached day versions."""
from sqlalchemy import Column, String, Integer, Date, DateTime, ForeignKey, JSON, Index
from database import Base
from .models import uid, utcnow


class CoverageReview(Base):
    __tablename__ = 'store_lifecycle_coverage_reviews'
    __table_args__ = (Index('ix_sl_coverage_scope', 'profile_id', 'domain', 'first', 'last', 'created_at'),)
    id = Column(String(36), primary_key=True, default=uid)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id'), nullable=False)
    domain = Column(String(24), nullable=False)
    first = Column(Date, nullable=False)
    last = Column(Date, nullable=False)
    fingerprints = Column(JSON, nullable=False)
    zero_dates = Column(JSON, nullable=False, default=list)
    timezone = Column(String(80), nullable=False)
    currency = Column(String(8), nullable=False)
    attribution_window_days = Column(Integer)
    maturity_status = Column(String(24), nullable=False)
    batch_reference = Column(String(500), nullable=False)
    reason = Column(String(1000), nullable=False)
    evidence = Column(JSON, nullable=False, default=list)
    reviewed_by = Column(Integer, ForeignKey('users.id'), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
