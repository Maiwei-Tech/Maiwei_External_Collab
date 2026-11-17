"""Portal-owned task journal. No runtime DDL."""
from datetime import UTC, datetime
from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, UniqueConstraint, Index
from database import Base

def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)

DEFAULT_DIGITAL_RECIPIENTS = ("演示人员014", "演示人员018")


class ReturnsSetting(Base):
    __tablename__ = "amz_returns_settings"
    id = Column(Integer, primary_key=True)
    shops = Column(JSON, nullable=False, default=list)
    send_enabled = Column(Boolean, nullable=False, default=False)
    digital_recipients = Column(JSON, default=lambda: list(DEFAULT_DIGITAL_RECIPIENTS))
    activation_month = Column(String(7), nullable=False)
    updated_by = Column(Integer)


class ReturnsJob(Base):
    __tablename__ = "amz_returns_jobs"
    id = Column(String(32), primary_key=True)
    shop = Column(String(32), nullable=False)
    month = Column(String(7), nullable=False)
    status = Column(String(24), nullable=False, default="queued")
    stage = Column(String(24), nullable=False, default="auth")
    params = Column(JSON, nullable=False)
    route = Column(JSON, nullable=False, default=dict)
    checkpoint = Column(JSON, nullable=False, default=dict)
    summary = Column(JSON, nullable=False, default=dict)
    data_complete = Column(Boolean, nullable=False, default=False)
    message = Column(String(500), nullable=False, default="等待调度")
    error_code = Column(String(40))
    failures = Column(Integer, nullable=False, default=0)
    failure_since = Column(DateTime)
    next_run_at = Column(DateTime, nullable=False, default=utcnow)
    lease_token = Column(String(32))
    lease_until = Column(DateTime)
    created_by = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    updated_at = Column(DateTime, nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint("shop", "month", name="uq_amz_returns_period"),
                      Index("ix_amz_returns_due", "status", "next_run_at"))

class ReturnsItem(Base):
    __tablename__ = "amz_returns_items"
    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(32), nullable=False, index=True)
    fingerprint = Column(String(64), nullable=False)
    raw = Column(JSON, nullable=False)
    marketplace = Column(String(32))
    status = Column(String(24), nullable=False, default="unverified")
    attempts = Column(Integer, nullable=False, default=0)
    result = Column(JSON)
    problem = Column(String(300))
    __table_args__ = (UniqueConstraint("job_id", "fingerprint", name="uq_amz_returns_item"),)

class ReturnsDelivery(Base):
    __tablename__ = "amz_returns_deliveries"
    id = Column(String(32), primary_key=True)
    job_id = Column(String(32), unique=True)
    shop = Column(String(32), nullable=False, index=True)
    start = Column(String(10), nullable=False)
    end = Column(String(10), nullable=False)
    status = Column(String(24), nullable=False)
    recipient = Column(JSON, nullable=False, default=dict)
    request_uuid = Column(String(36), nullable=False)
    message_id = Column(String(100))
    receipt = Column(JSON, nullable=False, default=dict)
    origin = Column(String(64), nullable=False, default="portal")
    created_at = Column(DateTime, nullable=False, default=utcnow)
