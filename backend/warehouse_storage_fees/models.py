from sqlalchemy import Boolean, Column, Date, DateTime, Integer, JSON, String, UniqueConstraint
from database import Base


class FeeSettings(Base):
    __tablename__ = "warehouse_storage_fee_settings"
    id = Column(Integer, primary_key=True)
    warehouses = Column(JSON, nullable=False)
    effective_from = Column(Date, nullable=False)
    auto_refresh = Column(Boolean, nullable=False, default=False)
    version = Column(Integer, nullable=False)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class FeeReview(Base):
    __tablename__ = "warehouse_storage_fee_reviews"
    id = Column(Integer, primary_key=True)
    batch_key = Column(String(64), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    request_id = Column(String(36), nullable=False, unique=True)
    payload = Column(JSON, nullable=False)
    author_id = Column(Integer, nullable=False)
    author_name = Column(String(100), nullable=False)
    created_at = Column(DateTime, nullable=False)
    __table_args__ = (UniqueConstraint("batch_key", "revision", name="uq_storage_fee_review_revision"),)


class FeeRun(Base):
    __tablename__ = "warehouse_storage_fee_runs"
    id = Column(Integer, primary_key=True)
    request_id = Column(String(36), nullable=False, unique=True)
    month = Column(Date, nullable=False, index=True)
    active_key = Column(String(20), unique=True)
    status = Column(String(20), nullable=False)
    settings = Column(JSON, nullable=False)
    result = Column(JSON)
    progress = Column(String(240), nullable=False, default="等待取数")
    error = Column(String(300), nullable=False, default="")
    creator_id = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime)
