"""运营发货工作批次及明确关联；不写入 ERP 库存或审批源表。"""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String
from sqlalchemy.orm import deferred

from database import Base

CREATION_RECORD_SID = "__creation_record__"


class ShippingTrackBatch(Base):
    __tablename__ = "shipping_track_batches"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    owner_id = Column(Integer, nullable=False)
    operator = Column(String(120), nullable=False)
    sid = Column(String(80), nullable=False)
    shop = Column(String(120), nullable=False)
    plan_date = Column(Date, nullable=False)
    request_key = Column(String(36), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    items = Column(JSON, nullable=False)
    audit = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    
    creation_record = deferred(Column(JSON(none_as_null=True)))
    draft_file = deferred(Column(LargeBinary))
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (Index("ix_shipping_track_batches_owner_shop", "owner_id", "sid", "created_at"),)


class ShippingTrackLink(Base):
    __tablename__ = "shipping_track_links"

    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey("shipping_track_batches.id"), nullable=False, index=True)
    source_line_id = Column(String(120), nullable=False, unique=True)
    serial_number = Column(String(120), nullable=False)
    sku = Column(String(120), nullable=False)
    plan_qty = Column(Integer, nullable=False)
    allocations = Column(JSON, nullable=False)
    dispatch_date = Column(Date)
    arrived_date = Column(Date)
    eta_days = Column(Integer)
    note = Column(String(1000), nullable=False, default="")
    events = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}
