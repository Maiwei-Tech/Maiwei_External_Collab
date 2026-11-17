"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    JSON,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base



_PK = BigInteger().with_variant(Integer, "sqlite")


_JSON = JSON().with_variant(JSONB, "postgresql")





PROCESS_ORDER_STATUSES = ("待创建", "已创建", "已完成")


class WarehouseInboundRecord(Base):
    """一行 = 一次入库提交(SKU 级)= **一个货架、一个数量**。"""

    __tablename__ = "warehouse_inbound_records"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    
    
    
    
    unit_id = Column(BigInteger, index=True)

    
    
    
    sku = Column(String(255), index=True)
    
    
    order_sn = Column(String(64), index=True)

    
    
    
    
    
    
    board_no = Column(String(64), index=True)

    
    
    
    
    
    
    
    
    wid = Column(BigInteger, index=True)

    
    
    
    
    
    
    
    supplier_id = Column(BigInteger, index=True)

    
    
    good_num = Column(Integer, nullable=False, default=0)
    
    bad_num = Column(Integer, nullable=False, default=0)

    
    
    
    shelf_code = Column(String(64), index=True)

    
    
    
    
    
    
    
    force_reason = Column(String(64))

    
    
    
    
    idempotent_code = Column(String(64), nullable=False, unique=True, index=True)

    
    
    
    
    
    
    kind = Column(String(8), index=True, default="single")
    
    
    ptp_sn = Column(String(64), index=True)
    
    
    
    
    
    combo_json = Column(_JSON)

    
    
    
    
    lingxing_order_sn = Column(String(64), index=True)
    
    
    lingxing_json = Column(_JSON)
    
    
    
    
    lingxing_ok = Column(Boolean)

    
    operator_id = Column(BigInteger, index=True)
    
    
    operator_name = Column(String(64))

    created_at = Column(DateTime, nullable=False, server_default=func.now())


class WarehouseShelf(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_shelves"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    
    code = Column(String(64), nullable=False, unique=True, index=True)

    
    
    name = Column(String(64), nullable=False, unique=True)

    created_at = Column(DateTime, nullable=False, server_default=func.now())


class WarehouseProcessOrder(Base):
    """一行 = 一笔实际入库对应的人工加工待办。

    门户登记待办后由人到领星办理，再逐笔人工确认；当前未接入加工结果核验。
    「待创建」为主要待办状态，「已创建」保留兼容历史，「已完成」为人工收尾。
    """

    __tablename__ = "warehouse_process_orders"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    inbound_record_id = Column(BigInteger, nullable=True, unique=True, index=True)
    ptp_no = Column(String(64), index=True)                 
    lingxing_process_sn = Column(String(64), index=True)    
    combo_sku = Column(String(255), index=True)             
    quantity_num = Column(Integer, nullable=False, default=0)

    status = Column(String(16), nullable=False, default="待创建", index=True)
    lingxing_json = Column(_JSON)                           

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class WarehouseInboundReconciliation(Base):
    """人工确认已在领星处理的审计，保存原记录、确认人和时间。"""

    __tablename__ = "warehouse_inbound_reconciliations"

    id = Column(_PK, primary_key=True, autoincrement=True)
    record_id = Column(BigInteger, nullable=False, index=True)
    child_index = Column(Integer, nullable=False)
    order_sn = Column(String(64), nullable=False)
    target_json = Column(_JSON, nullable=False)
    evidence_json = Column(_JSON)
    status = Column(String(16), nullable=False, default="pending")
    message = Column(String(300), nullable=False)
    created_by_id = Column(BigInteger)
    created_by_name = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False)
    confirmed_at = Column(DateTime)
    confirmed_by_id = Column(BigInteger)
    confirmed_by_name = Column(String(64))
    note = Column(String(1000))
    
    claimed_line_key = Column(String(64), unique=True)
