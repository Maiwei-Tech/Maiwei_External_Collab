"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    String,
    func,
)

from database import Base



_PK = BigInteger().with_variant(Integer, "sqlite")


class WarehouseOutboundRecord(Base):
    """一行 = 一次出库提交(SKU 级)= **一个货架、一个数量**。"""

    __tablename__ = "warehouse_outbound_records"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    
    
    unit_id = Column(BigInteger, index=True)

    
    
    sku = Column(String(255), index=True)
    
    order_sn = Column(String(64), index=True)
    
    
    board_no = Column(String(64), index=True)

    
    
    shelf_code = Column(String(64), index=True)

    
    quantity = Column(Integer, nullable=False, default=0)

    operator_id = Column(BigInteger, index=True)
    operator_name = Column(String(64))

    created_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
