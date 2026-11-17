from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, CheckConstraint
from database import Base


class ArtworkDeadlinePolicy(Base):
    __tablename__ = "ops_artwork_deadline_policy"
    id = Column(Integer, primary_key=True)
    activated_at = Column(DateTime, nullable=False)
    activated_by = Column(Integer, nullable=False)
    receiver_id = Column(Integer, nullable=False)


class OpeningPlan(Base):
    __tablename__ = "ops_opening_plans"
    id = Column(Integer, primary_key=True)
    week_start = Column(Date, nullable=False, index=True)
    title = Column(String(120), nullable=False)
    owner_id = Column(Integer, nullable=False, index=True)
    state = Column(String(20), nullable=False, default="draft")
    version = Column(Integer, nullable=False, default=1)
    previous_id = Column(Integer, ForeignKey("ops_opening_plans.id"), unique=True)
    reason = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    published_at = Column(DateTime)


class OpeningPlanItem(Base):
    __tablename__ = "ops_opening_plan_items"
    __table_args__ = (
        UniqueConstraint("plan_id", "employee_id", "work_date", name="uq_opening_plan_employee_day"),
        CheckConstraint("target_count IS NULL OR target_count >= 0", name="ck_opening_target_nonnegative"),
    )
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("ops_opening_plans.id"), nullable=False, index=True)
    employee_id = Column(Integer, nullable=False, index=True)
    employee_name = Column(String(100), nullable=False)
    team_name = Column(String(255), nullable=False)
    work_date = Column(Date, nullable=False, index=True)
    target_count = Column(Integer)
    note = Column(String(300), nullable=False, default="")


class OpeningActiveDay(Base):
    """One effective target per employee/date, including explicitly unassigned days."""
    __tablename__ = "ops_opening_active_days"
    employee_id = Column(Integer, primary_key=True)
    work_date = Column(Date, primary_key=True)
    plan_id = Column(Integer, ForeignKey("ops_opening_plans.id"), nullable=False, index=True)
    item_id = Column(Integer, ForeignKey("ops_opening_plan_items.id"), nullable=False, unique=True)


class OpeningPlanEvent(Base):
    __tablename__ = "ops_opening_plan_events"
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("ops_opening_plans.id"), nullable=False, index=True)
    action = Column(String(32), nullable=False)
    actor_id = Column(Integer, nullable=False)
    actor_name = Column(String(100), nullable=False)
    note = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False)


class OpeningPlanNotice(Base):
    """See the collaboration README for environment and data scope."""
    __tablename__ = "ops_opening_plan_notices"
    __table_args__ = (
        UniqueConstraint("plan_id", "employee_id", name="uq_opening_notice_plan_employee"),
    )
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("ops_opening_plans.id"), nullable=False, index=True)
    employee_id = Column(Integer, nullable=False, index=True)
    employee_name = Column(String(100), nullable=False)
    
    status = Column(String(20), nullable=False, default="pending")
    message = Column(String(300), nullable=False, default="")
    attempted_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False)


class OpeningWeeklyNotice(Base):
    """每周向组长发送的开品差额快照；发送意图与回执独立持久化。"""
    __tablename__ = "ops_opening_weekly_notices"
    __table_args__ = (
        UniqueConstraint("week_start", "department_id", "leader_id",
                         name="uq_opening_weekly_department_leader"),
    )
    id = Column(Integer, primary_key=True)
    week_start = Column(Date, nullable=False, index=True)
    department_id = Column(Integer, nullable=False)
    leader_id = Column(Integer, nullable=False)
    recipient_uid = Column(String(128))
    snapshot = Column(JSON, nullable=False)
    card = Column(JSON, nullable=False)
    request_uuid = Column(String(36), nullable=False, unique=True)
    status = Column(String(24), nullable=False, default="pending")
    message = Column(String(300), nullable=False, default="")
    message_id = Column(String(128))
    attempts = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False)
    attempted_at = Column(DateTime)
    sent_at = Column(DateTime)
