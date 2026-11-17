"""周一 Listing 巡检账本；只由部署迁移/空库 bootstrap 建表。"""
from datetime import UTC, datetime

from sqlalchemy import Column, Date, DateTime, Integer, JSON, String, UniqueConstraint
from database import Base


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


class WeeklyListingShop(Base):
    __tablename__ = "amz_listing_weekly_shops"
    __table_args__ = (UniqueConstraint("week_start", "shop", name="uq_listing_week_shop"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(Date, nullable=False, index=True)
    shop = Column(String(32), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    result = Column(JSON, nullable=False, default=dict)
    problem = Column(String(200))
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class WeeklyListingTraffic(Base):
    __tablename__ = "amz_listing_weekly_traffic"
    __table_args__ = (UniqueConstraint("week_start", "shop", name="uq_listing_week_traffic"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(Date, nullable=False, index=True)
    shop = Column(String(32), nullable=False)
    seller_id = Column(String(100), nullable=False)
    marketplace_id = Column(String(32), nullable=False)
    status = Column(String(20), nullable=False, default="new")
    report_id = Column(String(100))
    requested_at = Column(DateTime)
    next_attempt_at = Column(DateTime, nullable=False, default=utcnow)
    metrics = Column(JSON, nullable=False, default=dict)
    problem = Column(String(200))
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class WeeklyListingDelivery(Base):
    __tablename__ = "amz_listing_weekly_deliveries"
    __table_args__ = (UniqueConstraint("week_start", "user_id", "part", name="uq_listing_week_delivery"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(Date, nullable=False, index=True)
    user_id = Column(String(100), nullable=False)
    person = Column(String(100), nullable=False)
    part = Column(Integer, nullable=False)
    shops = Column(JSON, nullable=False)
    card = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    request_uuid = Column(String(36), nullable=False)
    message_id = Column(String(100))
    attempts = Column(Integer, nullable=False, default=0)
    problem = Column(String(200))
    updated_at = Column(DateTime, nullable=False, default=utcnow)
