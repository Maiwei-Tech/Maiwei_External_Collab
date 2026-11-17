"""文案候选和采用版本；与旧 SKU 全局文案分开存储。"""
from datetime import datetime

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint
from database import Base


class CopyDocument(Base):
    __tablename__ = "listing_copy_documents"
    __table_args__ = (UniqueConstraint("sku", "marketplace_id", "locale", name="uq_copy_document_site"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    sku = Column(String(64), nullable=False, index=True)
    marketplace_id = Column(String(32), nullable=False)
    locale = Column(String(16), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    draft = Column(JSON, nullable=False, default=dict)
    active_version = Column(Integer)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.now)


class CopyRun(Base):
    __tablename__ = "listing_copy_workbench_runs"
    __table_args__ = (Index("ix_copy_run_requester_status_time", "requested_by", "status", "created_at"),)
    id = Column(String(32), primary_key=True)
    document_id = Column(Integer, nullable=False, index=True)
    document_revision = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    request = Column(JSON, nullable=False)
    result = Column(JSON)
    error = Column(Text)
    requested_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime)


class CopyVersion(Base):
    __tablename__ = "listing_copy_site_versions"
    __table_args__ = (UniqueConstraint("document_id", "number", name="uq_copy_site_version"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(Integer, nullable=False, index=True)
    number = Column(Integer, nullable=False)
    content = Column(JSON, nullable=False)
    facts = Column(JSON, nullable=False)
    source_fingerprint = Column(String(64), nullable=False)
    provenance = Column(JSON, nullable=False)
    adopted_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
