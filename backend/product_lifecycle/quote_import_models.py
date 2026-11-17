"""物流原表识别草稿与不可变报价版本；仅由部署迁移建表。"""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import deferred
from database import Base
from product_lifecycle.models import _JSON, _PK


class QuoteImport(Base):
    __tablename__ = "logistics_quote_import"
    __table_args__ = (UniqueConstraint("file_hash", "carrier", name="uq_quote_import_file_carrier"),)
    id = Column(_PK, primary_key=True, autoincrement=True)
    filename = Column(String(255), nullable=False)
    file_hash = Column(String(64), nullable=False)
    
    content = deferred(Column(LargeBinary, nullable=False))
    carrier = Column(String(64), nullable=False, default="")
    document = Column(_JSON, nullable=False)
    rows = Column(_JSON, nullable=False, default=list)
    chunks_done = Column(_JSON, nullable=False, default=list)
    status = Column(String(24), nullable=False, default="draft")
    revision = Column(Integer, nullable=False, default=1)
    working_token = Column(String(64))
    working_at = Column(DateTime)
    error = Column(Text)
    created_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class QuoteVersion(Base):
    __tablename__ = "logistics_quote_version"
    id = Column(_PK, primary_key=True, autoincrement=True)
    quote_id = Column(_PK, ForeignKey("logistics_quote.id"), nullable=False, index=True)
    batch_id = Column(_PK, ForeignKey("logistics_quote_import.id"), index=True)
    effective_from = Column(Date, nullable=False, index=True)
    snapshot = Column(_JSON, nullable=False)
    created_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False)
    reason = Column(Text, nullable=False)


class QuoteLayout(Base):
    __tablename__ = "logistics_quote_layout"
    carrier = Column(String(64), primary_key=True)
    signature = Column(String(64), primary_key=True)
    instructions = Column(Text, nullable=False)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False)
