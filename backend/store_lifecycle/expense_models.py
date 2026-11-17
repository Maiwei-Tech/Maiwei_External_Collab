"""Immutable submitted expense snapshots and private attachment payloads."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON,
                        LargeBinary, Numeric, String, UniqueConstraint)
from database import Base
from sqlalchemy.orm import relationship
from .form_models import FormSubmission  


def now():
    return datetime.now(timezone.utc)


class TopupPolicy(Base):
    __tablename__ = "store_lifecycle_topup_policy"
    id = Column(Integer, primary_key=True)
    version = Column(Integer, nullable=False, default=1)
    director_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))
    departments = Column(JSON, nullable=False)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now)
    __mapper_args__ = {"version_id_col": version}


class ExpenseRequest(Base):
    __tablename__ = "store_lifecycle_expense_requests"
    __table_args__ = (UniqueConstraint("applicant_id", "client_request_id", name="uq_sl_expense_client"),)

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), nullable=False, index=True)
    applicant_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    applicant_name = Column(String(100), nullable=False)
    client_request_id = Column(String(36), nullable=False)
    input_hash = Column(String(64), nullable=False)
    category = Column(String(80), nullable=False)
    category_label = Column(String(120), nullable=False)
    category_version = Column(Integer, nullable=False, default=1)
    amount = Column(Numeric(18, 4), nullable=False)
    currency = Column(String(3), nullable=False)
    reason = Column(String(500), nullable=False)
    extended_fields = Column(JSON, nullable=False, default=dict)
    submit_status = Column(String(30), nullable=False, default="DRAFT", index=True)
    approval_status = Column(String(30), nullable=False, default="UNKNOWN")
    request_uuid = Column(String(36), nullable=False, unique=True, default=lambda: str(uuid4()))
    instance_code = Column(String(100), unique=True)
    form_snapshot = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=False, default=dict)
    preview_hash = Column(String(64))
    preview_expires_at = Column(DateTime(timezone=True))
    attempted_at = Column(DateTime(timezone=True))
    previous_id = Column(String(36), ForeignKey("store_lifecycle_expense_requests.id"))
    resubmit_reason = Column(String(500))
    version = Column(Integer, nullable=False, default=1)
    deleted = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now, index=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now)
    source_updated_at = Column(DateTime(timezone=True))
    synced_at = Column(DateTime(timezone=True))
    last_polled_at = Column(DateTime(timezone=True))
    terminal_at = Column(DateTime(timezone=True))
    source_started_at = Column(DateTime(timezone=True))
    source_finished_at = Column(DateTime(timezone=True))
    sync_status = Column(String(20), nullable=False, default="UNKNOWN")
    sync_error_code = Column(String(80))
    sync_error_message = Column(String(300))


class Attachment(Base):
    __tablename__ = "store_lifecycle_attachments"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    object_type = Column(String(20), nullable=False, index=True)
    object_id = Column(String(36), nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(255), nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)


class ApprovalLink(Base):
    __tablename__ = "store_lifecycle_approval_links"
    __table_args__ = (UniqueConstraint("instance_code", "profile_id", name="uq_sl_approval_profile"),
                      Index("uq_sl_stop_instance_row", "instance_code", "stop_row_number", unique=True))
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    profile_id = Column(String(36), ForeignKey("store_lifecycle_profiles.id"), nullable=False, index=True)
    instance_code = Column(String(100), nullable=False)
    approval_code = Column(String(100), nullable=False)
    flow_type = Column(String(40), nullable=False)
    status = Column(String(30), nullable=False)
    linked_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    allocation_note = Column(String(500), nullable=False)
    stop_row_number = Column(Integer)
    stop_site_text = Column(String(200))
    stop_platform = Column(String(30))
    stop_source_fingerprint = Column(String(64))
    payment_rows = relationship("PaymentRow", order_by="PaymentRow.row_number", back_populates="link")
    synced_at = Column(DateTime(timezone=True), nullable=False, default=now)
    created_at = Column(DateTime(timezone=True), default=now)
    source_started_at = Column(DateTime(timezone=True))
    source_finished_at = Column(DateTime(timezone=True))
    source_updated_at = Column(DateTime(timezone=True))
    last_polled_at = Column(DateTime(timezone=True))
    terminal_at = Column(DateTime(timezone=True))
    sync_status = Column(String(20), nullable=False, default="UNKNOWN")
    sync_error_code = Column(String(80))
    sync_error_message = Column(String(300))


class PaymentRow(Base):
    """Only the fields approved for the linked shop. Never copy the native form."""
    __tablename__ = "store_lifecycle_payment_rows"
    link_id = Column(String(36), ForeignKey("store_lifecycle_approval_links.id", ondelete="CASCADE"), primary_key=True)
    row_number = Column(Integer, primary_key=True)
    instance_code = Column(String(100), nullable=False)
    site_text = Column(String(200), nullable=False)
    purpose = Column(String(200), nullable=False)
    amount = Column(Numeric(20, 4), nullable=False)
    currency = Column(String(3), nullable=False)
    __table_args__ = (UniqueConstraint("instance_code", "row_number", name="uq_sl_payment_instance_row"),)
    link = relationship("ApprovalLink", back_populates="payment_rows")
