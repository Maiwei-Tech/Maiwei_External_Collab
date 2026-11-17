"""独立周五结果和发送账本，不与周一异常监控共用去重键。"""
from sqlalchemy import Column, Date, DateTime, Integer, JSON, String, UniqueConstraint

from database import Base
from .weekly_models import utcnow


class ListingGrowthShop(Base):
    __tablename__ = "amz_listing_growth_shops"
    __table_args__ = (UniqueConstraint("run_date", "shop", name="uq_listing_growth_shop"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_date = Column(Date, nullable=False, index=True)
    shop = Column(String(32), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    result = Column(JSON, nullable=False, default=dict)
    problem = Column(String(500))
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class ListingGrowthDelivery(Base):
    __tablename__ = "amz_listing_growth_deliveries"
    __table_args__ = (UniqueConstraint("run_date", "user_id", "part", name="uq_listing_growth_delivery"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_date = Column(Date, nullable=False, index=True)
    user_id = Column(String(100), nullable=False)
    person = Column(String(100), nullable=False)
    part = Column(Integer, nullable=False)
    shops = Column(JSON, nullable=False)
    card = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    request_uuid = Column(String(36), nullable=False, unique=True)
    message_id = Column(String(100))
    attempts = Column(Integer, nullable=False, default=0)
    problem = Column(String(200))
    updated_at = Column(DateTime, nullable=False, default=utcnow)
