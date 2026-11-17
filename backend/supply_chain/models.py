from datetime import datetime

from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint, func, text
from database import Base


class ImportBatch(Base):
    __tablename__ = "supply_chain_imports"
    id = Column(Integer, primary_key=True)
    requester_id = Column(Integer, nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    digest = Column(String(64), nullable=False)
    content = Column(LargeBinary, nullable=False)
    rows = Column(JSON, nullable=False)
    status = Column(String(24), default="preview", nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    confirmed_at = Column(DateTime)
    archive_status = Column(String(24), nullable=False, default="not_requested", server_default=text("'not_requested'"), index=True)
    archive = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))


class Task(Base):
    __tablename__ = "supply_chain_tasks"
    id = Column(Integer, primary_key=True)
    sku = Column(String(100), unique=True, nullable=False)
    product_name = Column(String(300), nullable=False)
    batch_id = Column(Integer, ForeignKey("supply_chain_imports.id"), nullable=False)
    row_number = Column(Integer, nullable=False)
    requester_id = Column(Integer, nullable=False, index=True)
    coordinator_id = Column(Integer, nullable=False, index=True)
    assignee_id = Column(Integer, index=True)
    status = Column(String(32), default="pending_assignment", nullable=False, index=True)
    version = Column(Integer, default=1, nullable=False)
    workflow_version = Column(Integer, default=1, server_default=text("1"), nullable=False)
    requirements = Column(JSON, nullable=False)
    source_data = Column(JSON, nullable=False)
    image_asset_id = Column(Integer)
    due_date = Column(Date)
    selected_candidate_id = Column(Integer)
    outcome = Column(String(24))
    reason_code = Column(String(32))
    reason = Column(Text)
    writeback_status = Column(String(24), default="not_ready", nullable=False)
    writeback_message = Column(String(300))
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, nullable=False)
    submitted_at = Column(DateTime)
    completed_at = Column(DateTime, index=True)
    __table_args__ = (Index("uq_sc_tasks_sku_case", func.upper(sku), unique=True),)


class Candidate(Base):
    __tablename__ = "supply_chain_candidates"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), nullable=False, index=True)
    author_id = Column(Integer, nullable=False)
    data = Column(JSON, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, nullable=False)


class Asset(Base):
    __tablename__ = "supply_chain_assets"
    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey("supply_chain_imports.id"), index=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), index=True)
    uploaded_by = Column(Integer, nullable=False)
    filename = Column(String(200), nullable=False)
    kind = Column(String(20), nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    content = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class Event(Base):
    __tablename__ = "supply_chain_events"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), nullable=False, index=True)
    action = Column(String(40), nullable=False)
    actor_id = Column(Integer, nullable=False)
    actor_name = Column(String(100), nullable=False)
    note = Column(Text, nullable=False, default="")
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class Credit(Base):
    __tablename__ = "supply_chain_credits"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), nullable=False, index=True)
    
    active_sku = Column(String(100), unique=True)
    sku = Column(String(100), nullable=False)
    product_name = Column(String(300), nullable=False)
    user_id = Column(Integer, nullable=False, index=True)
    user_name = Column(String(100), nullable=False)
    approved_by = Column(Integer, nullable=False)
    approved_at = Column(DateTime, default=datetime.now, nullable=False, index=True)
    revoked_at = Column(DateTime)
    revoked_by = Column(Integer)
    revoke_reason = Column(Text)


class RegistrationJob(Base):
    """Approved payload, not an instruction to execute in a web process."""
    __tablename__ = "supply_chain_registration_jobs"
    __table_args__ = (UniqueConstraint("task_id", "approval_version", name="uq_sc_registration_approval"),)
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), nullable=False, index=True)
    approval_version = Column(Integer, nullable=False)
    status = Column(String(32), default="awaiting_integration", nullable=False, index=True)
    snapshot = Column(JSON, nullable=False)
    message = Column(String(300), nullable=False)
    progress = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    run_token = Column(String(36))
    lease_until = Column(DateTime)
    next_attempt_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, nullable=False)


class ReferenceReview(Base):
    """One leader decision for a frozen job and the exact company matches found."""
    __tablename__ = "supply_chain_reference_reviews"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("supply_chain_tasks.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("supply_chain_registration_jobs.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    snapshot_hash = Column(String(64), nullable=False)
    match_hash = Column(String(64), nullable=False)
    matches = Column(JSON, nullable=False)
    reviewer_ids = Column(JSON, nullable=False, default=list)
    status = Column(String(20), nullable=False, default="pending")
    decided_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))
    decided_by_name = Column(String(100))
    decided_at = Column(DateTime)
    note = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)
    __table_args__ = (Index("ix_sc_reference_review_pending", "status", "updated_at", "id"),)


TABLES = tuple(m.__table__ for m in (ImportBatch, Task, Candidate, Asset, Event, Credit, RegistrationJob, ReferenceReview))
