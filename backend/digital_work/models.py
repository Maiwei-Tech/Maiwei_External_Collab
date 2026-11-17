from datetime import datetime

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import deferred, relationship
from database import Base


class Demand(Base):
    __tablename__ = "digital_work_demands"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False)
    requester_id = Column(Integer, nullable=True, index=True)
    owner_id = Column(Integer, nullable=True, index=True)
    coordinator_id = Column(Integer, nullable=True, index=True)
    return_target = Column(String(16), nullable=False, default="requester")
    assigned_at = Column(DateTime, nullable=True)
    started_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, nullable=False)
    priority = Column(String(16), nullable=False, default="normal")
    status = Column(String(24), nullable=False, default="submitted", index=True)
    progress = Column(Integer, nullable=False, default=0)
    cycle = Column(String(16), nullable=False, default="once")
    cycle_note = Column(String(500), nullable=False, default="")
    frequency = Column(Numeric(10, 1), nullable=False, default=1)
    baseline_hours = Column(Numeric(10, 1), nullable=False, default=0)
    estimated_hours = Column(Numeric(10, 1), nullable=False, default=0)
    due_date = Column(Date, nullable=True)
    acceptance = Column(Text, nullable=False, default="")
    sop_url = Column(String(2000), nullable=False, default="")
    recording_url = Column(String(2000), nullable=False, default="")
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)
    completed_at = Column(DateTime, nullable=True)
    developers = relationship("DevelopmentMember", cascade="all, delete-orphan", lazy="selectin")


class DevelopmentMember(Base):
    __tablename__ = "digital_work_development_members"
    __table_args__ = (UniqueConstraint("demand_id", "user_id", name="uq_digital_work_member"),)
    id = Column(Integer, primary_key=True)
    demand_id = Column(Integer, ForeignKey("digital_work_demands.id"), nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    responsibility = Column(Text, nullable=False, default="")
    completed_at = Column(DateTime, nullable=True)
    completion_note = Column(Text, nullable=False, default="")


class Attachment(Base):
    __tablename__ = "digital_work_attachments"
    id = Column(Integer, primary_key=True)
    demand_id = Column(Integer, ForeignKey("digital_work_demands.id"), nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    size = Column(Integer, nullable=False)
    content = deferred(Column(LargeBinary, nullable=False))
    uploaded_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class DemandSource(Base):
    """一次性迁入证据；原始记录保留在主库，不覆盖后续业务编辑。"""
    __tablename__ = "digital_work_demand_sources"
    id = Column(Integer, primary_key=True)
    demand_id = Column(Integer, ForeignKey("digital_work_demands.id"), nullable=False, unique=True)
    source_key = Column(String(200), nullable=False, unique=True)
    source_code = Column(String(100), nullable=False)
    snapshot = Column(JSON, nullable=False)
    warnings = Column(JSON, nullable=False)
    imported_at = Column(DateTime, nullable=False, default=datetime.now)


class Entry(Base):
    """沟通、工时、反馈和变更审计只追加，不覆盖历史。"""
    __tablename__ = "digital_work_entries"

    id = Column(Integer, primary_key=True)
    demand_id = Column(Integer, ForeignKey("digital_work_demands.id"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    content = Column(Text, nullable=False)
    flow_snapshot = Column(JSON, nullable=True)
    author_id = Column(Integer, nullable=False, index=True)
    author_name = Column(String(100), nullable=False)
    work_date = Column(Date, nullable=True, index=True)
    minutes = Column(Integer, nullable=True)
    rating = Column(Integer, nullable=True)
    outcome = Column(String(16), nullable=True)
    link = Column(String(2000), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class Review(Base):
    __tablename__ = "digital_work_reviews"
    __table_args__ = (UniqueConstraint("month", "subject_id", name="uq_digital_work_review_month_subject"),)

    id = Column(Integer, primary_key=True)
    month = Column(String(7), nullable=False, index=True)
    subject_id = Column(Integer, nullable=False, index=True)
    reviewer_id = Column(Integer, nullable=False, index=True)
    template = Column(String(16), nullable=False)
    self_scores = Column(JSON, nullable=True)
    reviewer_scores = Column(JSON, nullable=True)
    self_comment = Column(Text, nullable=False, default="")
    reviewer_comment = Column(Text, nullable=False, default="")
    status = Column(String(16), nullable=False, default="draft")
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)


class HistoricalReview(Base):
    """飞书已通过的员工考核原件，与工作台新考核分开保留。"""
    __tablename__ = "digital_work_historical_reviews"
    id = Column(Integer, primary_key=True)
    source_code = Column(String(100), nullable=False, unique=True)
    month = Column(String(7), nullable=False, index=True)
    subject_id = Column(Integer, nullable=False, index=True)
    reviewer_id = Column(Integer, nullable=False, index=True)
    snapshot = Column(JSON, nullable=False)
    imported_by = Column(Integer, nullable=False)
    imported_at = Column(DateTime, nullable=False, default=datetime.now)


class ReviewRevision(Base):
    __tablename__ = "digital_work_review_revisions"

    id = Column(Integer, primary_key=True)
    review_id = Column(Integer, ForeignKey("digital_work_reviews.id"), nullable=False, index=True)
    author_id = Column(Integer, nullable=False)
    author_name = Column(String(100), nullable=False)
    action = Column(String(24), nullable=False)
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class DevelopmentSchedule(Base):
    __tablename__ = "digital_work_schedules"
    __table_args__ = (UniqueConstraint("demand_id", "user_id", name="uq_digital_work_schedule"),)
    id = Column(Integer, primary_key=True)
    demand_id = Column(Integer, ForeignKey("digital_work_demands.id"), nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    expected_date = Column(Date, nullable=True)
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    remaining_hours = Column(Numeric(10, 1), nullable=True)
    confirmed = Column(Integer, nullable=False, default=0)
    note = Column(Text, nullable=False, default="")
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)
