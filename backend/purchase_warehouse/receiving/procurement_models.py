"""原箱采购关联补救的独立回执；不修改已有质检或库存交付记录。"""
from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String
from sqlalchemy.dialects.postgresql import JSONB

from database import Base


class WarehouseProcurementCorrection(Base):
    __tablename__ = "warehouse_procurement_corrections"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    package_id = Column(BigInteger, nullable=False, index=True)
    kind = Column(String(16), nullable=False, default="purchase", server_default="purchase")
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    before_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    after_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    affected_item_ids = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    affected_unit_ids = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    status = Column(String(24), nullable=False)
    receipt_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    created_at = Column(DateTime, nullable=False)
    created_by = Column(BigInteger)
    created_by_name = Column(String(120))


class WarehousePackageWaybillAlias(Base):
    """核实号是原箱的附加查找键；原标签号码与原采购快照不改。"""
    __tablename__ = "warehouse_package_waybill_aliases"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    package_id = Column(BigInteger, nullable=False, index=True)
    number = Column(String(128), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False)
    created_by = Column(BigInteger)
    created_by_name = Column(String(120))
