from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects import mysql

from database import Base


JsonText = Text().with_variant(mysql.LONGTEXT, "mysql")


class Mwkj2PhListingLeadtimeDailySnapshot(Base):
    __tablename__ = "mwkj2_ph_listing_leadtime_daily_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_date",
            "scope_key",
            "group_type",
            name="uk_mwkj2_ph_listing_leadtime_daily",
        ),
        Index("ix_mwkj2_ph_leadtime_lookup", "scope_key", "group_type", "snapshot_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_date = Column(Date, nullable=False, index=True)
    scope_key = Column(String(96), nullable=False, default="company", index=True)
    group_type = Column(String(32), nullable=False, default="ph", index=True)
    opening_count = Column(Integer, nullable=False, default=0)
    listed_count = Column(Integer, nullable=False, default=0)
    unlisted_count = Column(Integer, nullable=False, default=0)
    listed_rate = Column(Numeric(8, 4), nullable=False, default=0)
    sale_listed_count = Column(Integer, nullable=False, default=0)
    total_hours = Column(BigInteger, nullable=False, default=0)
    total_days = Column(Numeric(14, 1), nullable=False, default=0)
    avg_hours = Column(Numeric(14, 1), nullable=False, default=0)
    avg_days = Column(Numeric(14, 1), nullable=False, default=0)
    min_days = Column(Numeric(14, 1), nullable=True)
    max_days = Column(Numeric(14, 1), nullable=True)
    summary_json = Column(JsonText, nullable=False, default="{}")
    top10_json = Column(JsonText, nullable=False, default="[]")
    details_json = Column(JsonText, nullable=False, default="[]")
    generated_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
