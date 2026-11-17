"""Private submission snapshots and immutable Feishu approval receipts."""
from uuid import uuid4

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB

from database import Base
from .models import utcnow


class ApprovalArchive(Base):
    __tablename__ = "store_lifecycle_approval_archives"
    __table_args__ = (
        UniqueConstraint("object_type", "object_id", name="uq_sl_archive_object"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    object_type = Column(String(20), nullable=False)
    object_id = Column(String(36), nullable=False)
    flow = Column(String(40), nullable=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    approval_code = Column(String(100), nullable=False)
    native_uuid = Column(String(36), nullable=False)
    instance_code = Column(String(100), unique=True)
    feishu_user_id = Column(String(100))
    department_id = Column(String(100))
    input_payload = Column(JSON().with_variant(JSONB(), "postgresql"))
    form_snapshot = Column(JSON().with_variant(JSONB(), "postgresql"))
    attachments = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    attachment_sync_status = Column(String(20), nullable=False, default="UNKNOWN", server_default="UNKNOWN")
    attachment_error = Column(String(300))
    raw_data = Column(JSON().with_variant(JSONB(), "postgresql"))
    status = Column(String(30), nullable=False, default="UNKNOWN", server_default="UNKNOWN")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    source_started_at = Column(DateTime(timezone=True))
    source_finished_at = Column(DateTime(timezone=True))
    source_updated_at = Column(DateTime(timezone=True))
    last_polled_at = Column(DateTime(timezone=True), index=True)
    terminal_at = Column(DateTime(timezone=True))
    synced_at = Column(DateTime(timezone=True))
    sync_status = Column(String(20), nullable=False, default="UNKNOWN", server_default="UNKNOWN")
    sync_error_code = Column(String(80))
    sync_error_message = Column(String(300))


class ApprovalReceipt(Base):
    __tablename__ = "store_lifecycle_approval_receipts"
    __table_args__ = (
        UniqueConstraint("archive_id", "raw_sha256", name="uq_sl_archive_receipt_digest"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    archive_id = Column(String(36), ForeignKey(
        "store_lifecycle_approval_archives.id", ondelete="CASCADE"), nullable=False)
    raw_sha256 = Column(String(64), nullable=False)
    raw_data = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    status = Column(String(30), nullable=False)
    received_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
