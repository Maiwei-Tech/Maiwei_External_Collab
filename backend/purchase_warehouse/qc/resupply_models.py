"""Explicit replenishment goods and material sources; never an inventory ledger."""
from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, JSON, String
from sqlalchemy.dialects.postgresql import JSONB

from database import Base

_PK = BigInteger().with_variant(Integer, "sqlite")
_JSON = JSON().with_variant(JSONB, "postgresql")


class WarehouseResupplyGoods(Base):
    __tablename__ = "warehouse_resupply_goods"
    id = Column(_PK, primary_key=True, autoincrement=True)
    resolution_id = Column(BigInteger, nullable=False, index=True)
    shipment_id = Column(BigInteger)
    arrival_id = Column(BigInteger, nullable=False, index=True)
    qc_item_id = Column(BigInteger, nullable=False)
    active_key = Column(String(80), unique=True)
    snapshot_json = Column(_JSON, nullable=False)
    cancelled = Column(Boolean, nullable=False, default=False)
    created_by = Column(BigInteger, nullable=False)
    created_by_name = Column(String(120), nullable=False)
    created_at = Column(DateTime, nullable=False)


class WarehouseResupplyMaterial(Base):
    __tablename__ = "warehouse_resupply_materials"
    id = Column(_PK, primary_key=True, autoincrement=True)
    unit_id = Column(BigInteger, nullable=False, index=True)
    sku = Column(String(255), nullable=False)
    active_key = Column(String(300), unique=True)
    mode = Column(String(24), nullable=False)
    source_item_id = Column(BigInteger, index=True)
    quantity = Column(Integer)
    snapshot_json = Column(_JSON, nullable=False)
    cancelled = Column(Boolean, nullable=False, default=False)
    needs_review = Column(Boolean, nullable=False, default=False)
    created_by = Column(BigInteger, nullable=False)
    created_by_name = Column(String(120), nullable=False)
    created_at = Column(DateTime, nullable=False)


class WarehouseResupplyWorkEvent(Base):
    __tablename__ = "warehouse_resupply_work_events"
    id = Column(_PK, primary_key=True, autoincrement=True)
    subject = Column(String(80), nullable=False, index=True)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    action = Column(String(24), nullable=False)
    revision = Column(Integer, nullable=False)
    before_json = Column(_JSON)
    after_json = Column(_JSON, nullable=False)
    receipt_json = Column(_JSON, nullable=False)
    actor_id = Column(BigInteger, nullable=False)
    actor_name = Column(String(120), nullable=False)
    recorded_at = Column(DateTime, nullable=False)
