"""Durable delivery intent; a report date is sent at most once per recipient."""
from sqlalchemy import Column, Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from database import Base


class PuhuoCohortDelivery(Base):
    __tablename__ = "puhuo_cohort_deliveries"
    __table_args__ = (
        UniqueConstraint("app_id", "chat_id", "report_date", name="uq_puhuo_cohort_delivery"),
    )

    id = Column(Integer, primary_key=True)
    app_id = Column(String(80), nullable=False)
    chat_id = Column(String(80), nullable=False)
    report_date = Column(Date, nullable=False)
    request_uuid = Column(String(36), nullable=False)
    card_sha256 = Column(String(64), nullable=False)
    card_json = Column(Text, nullable=False)
    status = Column(String(24), nullable=False)
    message_id = Column(String(80), nullable=True)
    receipt_json = Column(Text, nullable=False, default="{}")
    readback_json = Column(Text, nullable=False, default="{}")
    last_error = Column(String(160), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
