"""采购商品到货事实与逐次质检覆盖；不替代包裹身份或库存。"""
from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from database import Base

_PK = BigInteger().with_variant(Integer, "sqlite")
_JSON = JSON().with_variant(JSONB, "postgresql")


class WarehouseGoodsArrival(Base):
    __tablename__ = "warehouse_goods_arrivals"

    id = Column(_PK, primary_key=True, autoincrement=True)
    origin_qc_item_id = Column(BigInteger, nullable=True, unique=True)
    package_id = Column(BigInteger, index=True)
    order_sn = Column(String(80), nullable=True, index=True)
    item_id = Column(BigInteger, nullable=True)
    sku = Column(String(255), nullable=True)
    product_name = Column(String(500))
    received_quantity = Column(Integer)
    created_by = Column(BigInteger)
    created_by_name = Column(String(120))
    created_at = Column(DateTime, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    arrival_judgement = Column(String(24), nullable=False, default="unknown", server_default="unknown")
    remainder_state = Column(String(16))
    remainder_disposition = Column(String(24), nullable=False, default="available", server_default="available")
    disposition_unit_id = Column(BigInteger)
    is_void = Column(Boolean, nullable=False, default=False, server_default="false")
    assignment_status = Column(String(16), nullable=False, default="confirmed", server_default="confirmed")
    assignment_json = Column(_JSON)


class WarehouseQcQuantityBatch(Base):
    __tablename__ = "warehouse_qc_quantity_batches"

    id = Column(_PK, primary_key=True, autoincrement=True)
    unit_id = Column(BigInteger, nullable=False, unique=True)
    source_unit_id = Column(BigInteger, index=True)
    kind = Column(String(16), nullable=False)
    request_id = Column(String(36), unique=True)
    payload_sha256 = Column(String(64))
    submit_request_id = Column(String(36), unique=True)
    submit_sha256 = Column(String(64))
    rows_json = Column(_JSON, nullable=False)
    submitted_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False)
    created_by = Column(BigInteger)
    created_by_name = Column(String(120))
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    checked_scope = Column(String(16))
    draft_json = Column(_JSON)
    work_closed = Column(String(32))


class WarehouseQcQuantityRequest(Base):
    """多个显式来货可接同一未开工配套批，每次操作均有独立稳定回执。"""
    __tablename__ = "warehouse_qc_quantity_requests"

    request_id = Column(String(36), primary_key=True)
    source_unit_id = Column(BigInteger, nullable=False, index=True)
    unit_id = Column(BigInteger, nullable=False, index=True)
    payload_sha256 = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False)


class WarehousePurchaseArrivalJudgement(Base):
    """当前PO×采购明细的人工判断，独立于数量及每次处理完成状态。"""
    __tablename__ = "warehouse_purchase_arrival_judgements"
    __table_args__ = (UniqueConstraint("order_sn", "item_id", name="uq_warehouse_arrival_judgement_item"),)
    id = Column(_PK, primary_key=True, autoincrement=True)
    order_sn = Column(String(80), nullable=False, index=True)
    item_id = Column(BigInteger, nullable=False)
    judgement = Column(String(24), nullable=False, default="unknown")
    source_arrival_id = Column(BigInteger)
    revision = Column(Integer, nullable=False, default=1)
    changed_by = Column(BigInteger)
    changed_by_name = Column(String(120))
    changed_at = Column(DateTime, nullable=False)


class WarehouseQuantityOperation(Base):
    """原记录保存/更正/恢复的审计同时是稳定回执，不修改库存。"""
    __tablename__ = "warehouse_quantity_operations"
    request_id = Column(String(36), primary_key=True)
    payload_sha256 = Column(String(64), nullable=False)
    operation = Column(String(40), nullable=False)
    unit_id = Column(BigInteger, index=True)
    package_id = Column(BigInteger, index=True)
    before_json = Column(_JSON, nullable=False)
    after_json = Column(_JSON, nullable=False)
    receipt_json = Column(_JSON, nullable=False)
    actor_id = Column(BigInteger)
    actor_name = Column(String(120))
    created_at = Column(DateTime, nullable=False)
