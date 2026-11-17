from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, UniqueConstraint
from database import Base


class FeePeriod(Base):
    __tablename__ = 'warehouse_fee_periods'
    id = Column(String(160), primary_key=True)
    month = Column(String(7), nullable=False, index=True)
    project = Column(String(100), nullable=False)
    active_batch = Column(String(36))


class FeeBatch(Base):
    __tablename__ = 'warehouse_fee_batches'
    id = Column(String(36), primary_key=True)
    period_id = Column(String(160), ForeignKey('warehouse_fee_periods.id'), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    sha256 = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False)
    version = Column(Integer, nullable=False)
    created_by = Column(Integer, nullable=False)
    created_name = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    confirmed_by = Column(Integer)
    confirmed_at = Column(DateTime(timezone=True))
    summary = Column(JSON, nullable=False)
    issues = Column(JSON, nullable=False)
    __table_args__ = (UniqueConstraint('period_id', 'sha256', name='uq_warehouse_fee_file'),)


class FeeLine(Base):
    __tablename__ = 'warehouse_fee_lines'
    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(String(36), ForeignKey('warehouse_fee_batches.id'), nullable=False, index=True)
    grain = Column(String(16), nullable=False)
    fee_type = Column(String(30), nullable=False)
    sku = Column(String(255), nullable=False, default='')
    group_name = Column(String(255), nullable=False, default='')
    owner_name = Column(String(255), nullable=False, default='')
    warehouse = Column(String(100), nullable=False, default='')
    document_no = Column(String(255), nullable=False, default='')
    business_date = Column(String(30), nullable=False, default='')
    quantity = Column(Numeric(20, 2))
    amount = Column(Numeric(20, 2))
    sheet = Column(String(100), nullable=False)
    source_row = Column(Integer, nullable=False)
    payload = Column(JSON, nullable=False)
    __table_args__ = (Index('ix_warehouse_fee_sku_type', 'batch_id', 'grain', 'sku', 'fee_type'),)


class FeeAdjustment(Base):
    __tablename__ = 'warehouse_fee_adjustments'
    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(String(36), ForeignKey('warehouse_fee_batches.id'), nullable=False, index=True)
    line_id = Column(Integer, nullable=False)
    actor_id = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    before = Column(JSON, nullable=False)
    after = Column(JSON, nullable=False)
    reason = Column(String(1000), nullable=False)
