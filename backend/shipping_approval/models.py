from sqlalchemy import Column, Integer, String, DateTime, JSON, LargeBinary, ForeignKey, UniqueConstraint
from database import Base
from restock_board.supply_jobs import now_cn


class ShippingApprovalBatch(Base):
    __tablename__ = "shipping_approval_batches"
    id = Column(String(36), primary_key=True)
    owner_id = Column(Integer, nullable=False, index=True)
    source = Column(String(32), nullable=False)
    source_input = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=now_cn)
    __mapper_args__ = {"version_id_col": version}


class ShippingApprovalPlan(Base):
    __tablename__ = "shipping_approval_plans"
    __table_args__ = (UniqueConstraint("batch_id", "position"),)
    id = Column(String(36), primary_key=True)  
    batch_id = Column(String(36), ForeignKey("shipping_approval_batches.id"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    status = Column(String(24), nullable=False, default="draft")
    payload = Column(JSON, nullable=False)
    file_data = Column(LargeBinary, nullable=False)
    file_hash = Column(String(64), nullable=False)
    result = Column(JSON, nullable=False, default=dict)
    instance_code = Column(String(64), unique=True)
    version = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, nullable=False, default=now_cn)
    __mapper_args__ = {"version_id_col": version}


class ShippingApprovalClaim(Base):
    __tablename__ = "shipping_approval_claims"
    fingerprint = Column(String(64), primary_key=True)
    reference = Column(String(80), nullable=False)
    created_at = Column(DateTime, nullable=False, default=now_cn)


class ShippingApprovalSettings(Base):
    __tablename__ = "shipping_approval_settings"
    id = Column(Integer, primary_key=True)
    payload = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=now_cn)
    __mapper_args__ = {"version_id_col": version}
