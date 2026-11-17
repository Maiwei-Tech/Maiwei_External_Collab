"""Private Feishu payment source snapshots and explicit shop/team allocations."""
from uuid import uuid4

from sqlalchemy import (BigInteger, Boolean, Column, DateTime, ForeignKey, Integer,
                        JSON, Numeric, String, Text, false, func, text)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base


class PaymentImportRun(Base):
    __tablename__ = "feishu_payment_import_runs"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    approval_code = Column(String(100), nullable=False)
    requested_from_ms = Column(BigInteger, nullable=False)
    cutoff_ms = Column(BigInteger, nullable=False)
    status = Column(String(30), nullable=False)
    listed_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    fetched_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    eligible_row_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    excluded_row_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    error_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    manifest = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at = Column(DateTime(timezone=True))


class PaymentInstance(Base):
    __tablename__ = "feishu_payment_instances"

    instance_code = Column(String(100), primary_key=True)
    approval_code = Column(String(100), nullable=False)
    approval_name = Column(String(200), nullable=False)
    serial_number = Column(String(100), nullable=False)
    status = Column(String(30), nullable=False)
    reverted = Column(Boolean)
    source_start_ms = Column(BigInteger)
    source_end_ms = Column(BigInteger)
    raw_data = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    raw_sha256 = Column(String(64), nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    import_run_id = Column(String(36), ForeignKey("feishu_payment_import_runs.id"), nullable=False)
    parse_status = Column(String(30), nullable=False)
    parse_issues = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))


class PaymentLine(Base):
    __tablename__ = "feishu_payment_lines"

    instance_code = Column(String(100), ForeignKey("feishu_payment_instances.instance_code", ondelete="CASCADE"), primary_key=True)
    row_number = Column(Integer, primary_key=True)
    shop_name = Column(String(200))
    group_name = Column(String(200))
    amount = Column(Numeric(20, 4))
    currency = Column(String(3))
    purpose = Column(Text)
    ownership_text = Column(Text)
    ownership_source = Column(String(30), nullable=False)
    included = Column(Boolean, nullable=False, default=False, server_default=false(), index=True)
    exclusion_reason = Column(String(80))
