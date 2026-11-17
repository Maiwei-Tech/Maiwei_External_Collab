
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Column, DateTime, Integer, Numeric, String, Text, func,
)

from database import Base

_PK = BigInteger().with_variant(Integer, "sqlite")


ADJ_TYPES = ("special", "backfill", "reversal")


class ArtworkPerfAdjustment(Base):
    __tablename__ = "listing_artwork_perf_adjustments"

    id = Column(_PK, primary_key=True, autoincrement=True)

    month = Column(String(7), nullable=False, index=True)      
    designer_name = Column(String(64), nullable=False, index=True)
    business_line = Column(String(32), nullable=False, default="puhuo")

    delta_sets = Column(Numeric(8, 2), nullable=False)         
    adj_type = Column(String(16), nullable=False)              
    reason = Column(Text, nullable=False)                      

    operator_name = Column(String(64), nullable=False)
    operator_uid = Column(BigInteger)
    reviewed_by = Column(String(64))
    reviewed_at = Column(DateTime)

    
    reverses_id = Column(BigInteger, index=True)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
