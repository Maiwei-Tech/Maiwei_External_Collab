from sqlalchemy import Column, DateTime, Integer, JSON, Numeric, String, UniqueConstraint

from database import Base


class TargetSettings(Base):
    __tablename__ = "monthly_target_settings"
    id = Column(Integer, primary_key=True)
    reviewer_ids = Column(JSON, nullable=False, default=list)
    version = Column(Integer, nullable=False, default=1)


class TargetPeriod(Base):
    __tablename__ = "monthly_target_periods"
    month = Column(String(7), primary_key=True)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="open")
    rules = Column(JSON, nullable=False)
    settlement = Column(JSON)
    settled_by = Column(Integer)
    settled_at = Column(DateTime)


class MonthlyTarget(Base):
    __tablename__ = "monthly_targets"
    __table_args__ = (UniqueConstraint("month", "user_id", "site", name="uq_monthly_target_person_site"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    month = Column(String(7), nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    site = Column(String(8), nullable=False)
    team = Column(String(100), nullable=False)
    leader = Column(String(100), nullable=False)
    shops = Column(JSON, nullable=False)
    proposed = Column(Numeric(18, 2), nullable=False)
    measures = Column(String(2000), nullable=False)
    state = Column(String(20), nullable=False)
    reviewed = Column(Numeric(18, 2))
    formal = Column(Numeric(18, 2))
    version = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, nullable=False)
    published_at = Column(DateTime)
    published_by = Column(Integer)


class TargetEvent(Base):
    __tablename__ = "monthly_target_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    month = Column(String(7), nullable=False, index=True)
    target_id = Column(Integer)
    actor_id = Column(Integer, nullable=False)
    action = Column(String(30), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)
