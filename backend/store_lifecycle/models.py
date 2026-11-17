"""Portal-owned records; schema installation belongs to deployment migrations."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Column, String, Integer, Boolean, Date, DateTime, JSON, Numeric, ForeignKey, UniqueConstraint, Index
from database import Base


def uid():
    return str(uuid4())


def utcnow():
    return datetime.now(timezone.utc)


class StoreProfile(Base):
    __tablename__ = 'store_lifecycle_profiles'
    __table_args__ = (UniqueConstraint('sid', 'marketplace_id', name='uq_sl_profile_sid_market'),)
    id = Column(String(36), primary_key=True, default=uid)
    portal_store_id = Column(Integer, ForeignKey('stores.id', ondelete='RESTRICT'), unique=True)
    business_row_id = Column(String(80), unique=True)
    sid = Column(String(80), index=True)
    seller_id = Column(String(100), index=True)
    marketplace_id = Column(String(80))
    name = Column(String(120), nullable=False)
    region = Column(String(40))
    aliases = Column(JSON, nullable=False, default=list)
    currency = Column(String(8))
    timezone = Column(String(80))
    owner_user_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'))
    applicant_user_id = Column(Integer, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    stage = Column(String(30), nullable=False, default='UNVERIFIED', index=True)
    amazon_status = Column(String(30), nullable=False, default='UNVERIFIED')
    new_shop_confirmed = Column(Boolean, nullable=False, default=False)
    nurture_start = Column(Date)
    first_shipment_date = Column(Date)
    nurture_paused_at = Column(Date)
    nurture_rule_version = Column(String(80))
    stop_items = Column(JSON, nullable=False, default=list)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class LifecycleEvent(Base):
    __tablename__ = 'store_lifecycle_events'
    __table_args__ = (
        UniqueConstraint('profile_id', 'source', 'source_event_id', 'type', name='uq_sl_event_source'),
        Index('ix_sl_events_profile_date', 'profile_id', 'occurred_date', 'id'),
    )
    id = Column(String(36), primary_key=True, default=uid)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'), index=True)
    object_type = Column(String(40), nullable=False, default='profile')
    object_id = Column(String(36), nullable=False)
    type = Column(String(50), nullable=False, index=True)
    occurred_at = Column(DateTime(timezone=True))
    occurred_date = Column(Date)
    date_precision = Column(String(10), nullable=False, default='UNKNOWN')
    source_timezone = Column(String(80))
    observed_at = Column(DateTime(timezone=True))
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    actor_user_id = Column(Integer, ForeignKey('users.id', ondelete='RESTRICT'), nullable=True)
    source = Column(String(40), nullable=False, default='manual')
    source_event_id = Column(String(200))
    evidence_status = Column(String(20), nullable=False, default='PENDING')
    quantity = Column(Numeric(18, 4))
    unit = Column(String(30))
    payload = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=list)
    corrects_id = Column(String(36), ForeignKey('store_lifecycle_events.id', ondelete='RESTRICT'))


class NurtureDay(Base):
    __tablename__ = 'store_lifecycle_nurture_days'
    __table_args__ = (UniqueConstraint('profile_id', 'date', name='uq_sl_nurture_day'),)
    id = Column(String(36), primary_key=True, default=uid)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    owner_user_id = Column(Integer)
    rule_version = Column(String(80), nullable=False)
    target = Column(Integer, nullable=False, default=1)
    verified_count = Column(Integer, nullable=False, default=0)
    status = Column(String(30), nullable=False, default='PENDING_REVIEW', index=True)
    evidence = Column(JSON, nullable=False, default=list)
    verification = Column(JSON, nullable=False, default=list)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class BenefitRecord(Base):
    __tablename__ = 'store_lifecycle_benefit_records'
    __table_args__ = (UniqueConstraint('scope', 'scope_key', 'policy_key', name='uq_sl_benefit_scope_policy'),)
    id = Column(String(36), primary_key=True, default=uid)
    scope = Column(String(10), nullable=False)
    scope_key = Column(String(100), nullable=False)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'))
    seller_id = Column(String(100))
    name = Column(String(200), nullable=False)
    policy_key = Column(String(120), nullable=False)
    policy_source = Column(String(1000), nullable=False)
    policy_version = Column(String(80), nullable=False)
    qualification = Column(String(20), nullable=False, default='PENDING')
    usage_status = Column(String(20))
    value_kind = Column(String(20), nullable=False, default='CREDIT')
    currency = Column(String(8))
    amount = Column(Numeric(18, 4))
    used = Column(Numeric(18, 4))
    remaining = Column(Numeric(18, 4))
    starts_on = Column(Date)
    claim_deadline = Column(Date)
    use_deadline = Column(Date)
    start_basis = Column(String(500))
    evidence = Column(JSON, nullable=False, default=list)
    verified_by = Column(Integer)
    verified_at = Column(DateTime(timezone=True))
    applicant_user_id = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class BenefitProfile(Base):
    __tablename__ = 'store_lifecycle_benefit_profiles'
    benefit_id = Column(String(36), ForeignKey('store_lifecycle_benefit_records.id', ondelete='RESTRICT'), primary_key=True)
    profile_id = Column(String(36), ForeignKey('store_lifecycle_profiles.id', ondelete='RESTRICT'), primary_key=True)
