"""Idempotency records for native store approval submissions."""
from uuid import uuid4

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, false

from database import Base
from .models import utcnow


class FormSubmission(Base):
    __tablename__ = "store_lifecycle_form_submissions"
    id = Column(String(36), primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    flow = Column(String(40), nullable=False)
    input_hash = Column(String(64), nullable=False)
    native_uuid = Column(String(36), nullable=False, unique=True, default=lambda: str(uuid4()))
    rejected = Column(Boolean, nullable=False, default=False, server_default=false())
    instance_code = Column(String(100), unique=True)
    context = Column(JSON)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
