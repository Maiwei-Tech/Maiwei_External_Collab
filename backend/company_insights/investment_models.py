"""Portal-owned expense attribution; original finance and ERP tables stay untouched."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, String, Integer, Numeric, Date, DateTime, JSON, ForeignKey, Index
from database import Base


def now():
    return datetime.now(timezone.utc)


class InvestmentEntry(Base):
    __tablename__ = "company_investment_entries"
    __table_args__ = (Index("ix_ci_investment_period_state", "period", "state"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    source_key = Column(String(220), nullable=False, unique=True)
    source_kind = Column(String(24), nullable=False, index=True)
    source_hash = Column(String(64), nullable=False)
    source = Column(JSON, nullable=False)
    source_period = Column(String(7), nullable=False)
    period = Column(String(7), nullable=False)
    occurred_on = Column(Date, nullable=False)
    date_basis = Column(String(60), nullable=False)
    amount = Column(Numeric(18, 4))
    currency = Column(String(8))
    category = Column(String(24), nullable=False)
    state = Column(String(24), nullable=False)
    source_valid = Column(Integer, nullable=False, default=1)
    shop_hints = Column(JSON, nullable=False, default=list)
    sku_hint = Column(String(160), nullable=False, default="")
    allocations = Column(JSON, nullable=False, default=list)
    linked_to = Column(String(36))
    payment_state = Column(String(24), nullable=False, default="unverified")
    payment_reference = Column(String(160), nullable=False, default="")
    note = Column(String(500), nullable=False, default="")
    version = Column(Integer, nullable=False, default=1)
    reviewed = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now)
    fetched_at = Column(DateTime(timezone=True), nullable=False, default=now)


class InvestmentAudit(Base):
    __tablename__ = "company_investment_audits"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    entry_id = Column(String(36), ForeignKey("company_investment_entries.id"), nullable=False, index=True)
    actor_uid = Column(Integer, nullable=False)
    event = Column(String(30), nullable=False)
    before = Column(JSON, nullable=False)
    after = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)


class InvestmentSourceRun(Base):
    __tablename__ = "company_investment_source_runs"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    period = Column(String(7), nullable=False, index=True)
    shop_ids = Column(JSON, nullable=False)
    results = Column(JSON, nullable=False)
    actor_uid = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)
