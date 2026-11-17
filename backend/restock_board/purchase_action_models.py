"""Persistent manual purchase actions; no scheduler or startup DDL."""
from sqlalchemy import Column, DateTime, Integer, JSON, String
from database import Base


class PurchaseAction(Base):
    __tablename__ = "ops_purchase_actions"
    id = Column(String(36), primary_key=True)
    owner_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    fingerprint = Column(String(64), nullable=False, index=True)
    identity = Column(JSON, nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String(16), nullable=False)
    result = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class PurchaseTraceCache(Base):
    __tablename__ = "ops_purchase_trace_cache"
    key = Column(String(64), primary_key=True)
    status = Column(String(24), nullable=False)
    signed_at = Column(String(40))
    queried_at = Column(DateTime, nullable=False)
    action_id = Column(String(36))
    carrier = Column(String(120))
    tracking = Column(String(100))
    result = Column(JSON)
    last_error = Column(JSON)
    expires_at = Column(DateTime)
    retry_after = Column(DateTime)
    lease_id = Column(String(36))
    lease_until = Column(DateTime)


class PurchaseActionGuard(Base):
    """One row serializes claims across Web workers; never held during HTTP."""
    __tablename__ = "ops_purchase_action_guard"
    id = Column(Integer, primary_key=True)
    quota_day = Column(String(10), nullable=False)
    issued = Column(Integer, nullable=False)
    plan_called_at = Column(DateTime)
