"""飞书新品及亚马逊异常表的只读镜像，不复用云仓质检异常单。"""
from datetime import UTC, datetime

from sqlalchemy import Column, DateTime, Index, Integer, String, Text, UniqueConstraint, text

from database import Base


def utcnow():
    return datetime.now(UTC)


class StockExceptionSyncState(Base):
    __tablename__ = "stock_check_exception_sync_state"

    id = Column(Integer, primary_key=True)
    source_token = Column(String(128), nullable=False)
    sheet_id = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, default="new")
    revision = Column(Integer, nullable=False, default=0)
    last_success_at = Column(DateTime(timezone=True))
    last_error = Column(String(200))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class StockExceptionRecord(Base):
    __tablename__ = "stock_check_exception_records"
    __table_args__ = (
        UniqueConstraint("source_id", "source_row", name="uq_stock_exception_source_row"),
        Index("ix_stock_exception_source_sku_po", "source_id", "sku", "purchase_order"),
        Index("ix_stock_exception_source_combo_po", "source_id", "combo_sku", "purchase_order"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, nullable=False, default=1, server_default=text("1"))
    source_row = Column(Integer, nullable=False)
    sku = Column(String(255), nullable=False, default="")
    combo_sku = Column(String(255), nullable=False, default="")
    purchase_order = Column(String(255), nullable=False, default="")
    bad_quantity = Column(Integer)
    quantity_status = Column(String(16), nullable=False)
    quantity_scope = Column(String(16), nullable=False, default="row")
    merged_bad_quantity = Column(Integer)
    quantity_range = Column(String(64), nullable=False, default="")
    detail = Column(Text, nullable=False, default="")
    handling_result = Column(Text, nullable=False, default="")
    handling_date = Column(String(64), nullable=False, default="")
    replenishment = Column(String(64), nullable=False, default="")
    source_url = Column(Text, nullable=False)
    source_snapshot_time = Column(DateTime(timezone=True), nullable=False)
