from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, JSON, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from database import Base


class WarehousePoUrgency(Base):
    __tablename__ = "warehouse_po_urgencies"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    order_sn = Column(String(80), nullable=False, index=True)
    
    active_order_sn = Column(String(80), unique=True)
    whole_order = Column(Boolean, nullable=False, default=False)
    
    targets = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    
    baseline_targets = Column(JSON().with_variant(JSONB, "postgresql"))
    reason = Column(Text, nullable=False)
    marked_by = Column(BigInteger, nullable=False)
    marked_by_name = Column(String(120), nullable=False)
    marked_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    cancelled_at = Column(DateTime)
    cancelled_by = Column(BigInteger)
    cancelled_by_name = Column(String(120))
    completed_at = Column(DateTime)
    notification_id = Column(Integer)
