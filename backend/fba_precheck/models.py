"""门户查询记录；不保存原文件或 Amazon 凭据。"""
from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, UniqueConstraint

from database import Base


class PrecheckRecord(Base):
    __tablename__ = "fba_precheck_records"
    __table_args__ = (
        UniqueConstraint("user_id", "store_id", "fingerprint", name="uq_fba_precheck_content"),
        Index("ix_fba_precheck_user_updated", "user_id", "updated_at"),
    )

    id = Column(String(36), primary_key=True)
    user_id = Column(Integer, nullable=False)
    store_id = Column(Integer, nullable=False)
    shop_name = Column(String(100), nullable=False)
    file_name = Column(String(255), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    plan_json = Column(JSON, nullable=False)
    results_json = Column(JSON, nullable=False, default=dict)
    total_rows = Column(Integer, nullable=False)
    checked_rows = Column(Integer, nullable=False, default=0)
    completed_rows = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    last_checked_at = Column(DateTime, nullable=True)
    lease_token = Column(String(36), nullable=True)
    lease_until = Column(DateTime, nullable=True)
    active_rows = Column(JSON, nullable=False, default=list)
