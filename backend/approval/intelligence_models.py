"""Feishu history and AI advice, separate from the Portal approval engine."""
from sqlalchemy import Column, DateTime, Integer, JSON, String, Text, func
from database import Base


class AiApprovalCase(Base):
    __tablename__ = "ai_approval_cases"
    serial = Column(String(32), primary_key=True)
    snapshot = Column(JSON, nullable=False)
    annotations = Column(JSON, nullable=False, default=dict)
    input_hash = Column(String(64), nullable=False)
    imported_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AiApprovalReview(Base):
    __tablename__ = "ai_approval_reviews"
    id = Column(Integer, primary_key=True, autoincrement=True)
    serial = Column(String(32), nullable=False, index=True)
    context_hash = Column(String(64), nullable=False)
    context_snapshot = Column(JSON, nullable=False)
    result = Column(JSON, nullable=False)
    model = Column(String(80), nullable=False)
    actor_id = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AiApprovalFollowup(Base):
    __tablename__ = "ai_approval_followups"
    id = Column(Integer, primary_key=True, autoincrement=True)
    serial = Column(String(32), nullable=False, index=True)
    owner_id = Column(Integer, nullable=False)
    owner_name = Column(String(100), nullable=False)
    question = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="open")
    version = Column(Integer, nullable=False, default=1)
    evidence = Column(Text, nullable=False, default="")
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AiApprovalAudit(Base):
    __tablename__ = "ai_approval_audits"
    id = Column(Integer, primary_key=True, autoincrement=True)
    actor_id = Column(Integer, nullable=False)
    action = Column(String(30), nullable=False)
    detail = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
