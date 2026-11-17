"""异常台 —— 异常单 + 处理明细。

一条异常可拆 N 条处理结论,因为「退不退货」「补不补货」是**每一部分数量各自的
属性**,不是整条异常的属性(现实案例:少货 25 套,12 套补发、13 套退款)。
硬约束: 异常总数 = Σ 明细数量。见设计文档 §5.3 / §5.5。
"""
from sqlalchemy import (
    BigInteger, Boolean, Column, Date, DateTime, Integer, JSON, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base




_PK = BigInteger().with_variant(Integer, "sqlite")



_JSON = JSON().with_variant(JSONB, "postgresql")


class WarehouseException(Base):
    """异常事实:什么货、坏了多少、谁在哪个节点发现的。"""

    __tablename__ = "warehouse_exceptions"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    source_type = Column(String(16), nullable=False)     
    
    
    
    
    
    source_ref = Column(BigInteger, index=True)

    sku = Column(String(255), index=True)
    product_name = Column(String(255))
    order_sn = Column(String(255), index=True)
    item_id = Column(BigInteger, index=True)             

    quantity_exception = Column(Integer, nullable=False)
    
    handling_quantity = Column(Integer)
    exception_type = Column(String(64))
    exception_detail = Column(Text)
    photos_json = Column(_JSON, nullable=False, default=list)

    reported_by = Column(BigInteger)
    reported_at = Column(DateTime, nullable=False, server_default=func.now())

    owner_role = Column(String(16))      
    owner_user_id = Column(BigInteger, index=True)
    owner_name = Column(String(255))

    status = Column(String(16), nullable=False, default="待决策")
    close_reject_reason = Column(Text)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class WarehouseExceptionResolution(Base):
    """处理明细 —— 承载 2×2 决策的地方。"""

    __tablename__ = "warehouse_exception_resolutions"

    id = Column(_PK, primary_key=True, autoincrement=True)
    exception_id = Column(BigInteger, nullable=False, index=True)
    quantity = Column(Integer, nullable=False)

    return_decision = Column(Boolean, nullable=False, default=False)    
    resupply_decision = Column(Boolean, nullable=False, default=False)  

    
    
    goods_disposition = Column(String(16))   
    warehouse_instruction = Column(Text)

    return_tracking_no = Column(String(128))
    
    resupply_tracking_no = Column(String(128), unique=True)

    
    return_method = Column(String(16))            
    pickup_code = Column(String(64))              
    
    
    pickup_date = Column(Date)
    return_ship_to = Column(Text)                 
    return_receipt_json = Column(_JSON)           
    return_card_json = Column(_JSON)              
    return_handled_by = Column(BigInteger)
    return_handled_by_name = Column(String(120))
    return_handled_at = Column(DateTime)

    refund_amount = Column(Numeric(12, 2))
    deduction_amount = Column(Numeric(12, 2))

    return_done = Column(Boolean, nullable=False, default=False)
    resupply_done = Column(Boolean, nullable=False, default=False)
    
    resupply_logistics_revision = Column(Integer)

    
    warehouse_handoff_required = Column(Boolean)
    warehouse_result_done = Column(Boolean)
    warehouse_manual_json = Column(_JSON)

    status = Column(String(16), nullable=False, default="待执行")   

    decided_by = Column(BigInteger)
    decided_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class WarehouseExceptionWorkEvent(Base):
    """不可变的报异常凭据、处理范围及整轮核对/恢复事实。"""

    __tablename__ = "warehouse_exception_work_events"
    id = Column(_PK, primary_key=True, autoincrement=True)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    exception_id = Column(BigInteger, index=True)
    unit_id = Column(BigInteger, index=True)
    qc_item_id = Column(BigInteger, index=True)
    action = Column(String(24), nullable=False)
    actor_id = Column(BigInteger, nullable=False)
    actor_name = Column(String(120), nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    payload_json = Column(_JSON, nullable=False)
    receipt_json = Column(_JSON, nullable=False)


class WarehouseResolutionHandoff(Base):
    """One current warehouse projection for one procurement resolution."""

    __tablename__ = "warehouse_resolution_handoffs"
    resolution_id = Column(BigInteger, primary_key=True)
    exception_id = Column(BigInteger, nullable=False, index=True)
    decision_revision = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False)
    decision_json = Column(_JSON, nullable=False)
    assignee_user_id = Column(BigInteger, index=True)
    assignee_name = Column(String(120))
    reply_status = Column(String(16), nullable=False, default="pending")
    completed = Column(Boolean, nullable=False, default=False)
    completed_quantity = Column(Integer)
    partial_unknown = Column(Boolean, nullable=False, default=False)
    offline_completed = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class WarehouseResolutionEvent(Base):
    """Append-only opinion, response and correction facts; UUID receipts are immutable."""

    __tablename__ = "warehouse_resolution_events"
    id = Column(_PK, primary_key=True, autoincrement=True)
    resolution_id = Column(BigInteger, nullable=False, index=True)
    exception_id = Column(BigInteger, nullable=False, index=True)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    action = Column(String(24), nullable=False)
    decision_revision = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False)
    actor_id = Column(BigInteger, nullable=False)
    actor_name = Column(String(120), nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    payload_json = Column(_JSON, nullable=False)
    receipt_json = Column(_JSON, nullable=False)
    voids_event_id = Column(BigInteger)


class WarehouseResupplyShipment(Base):
    """Procurement logistics information, never a physical receipt or completion."""

    __tablename__ = "warehouse_resupply_shipments"
    __table_args__ = (UniqueConstraint("resolution_id", "tracking_no", name="uq_warehouse_resupply_shipment_number"),)
    id = Column(_PK, primary_key=True, autoincrement=True)
    resolution_id = Column(BigInteger, nullable=False, index=True)
    tracking_no = Column(String(128))
    note = Column(Text)
    quantity = Column(Integer)
    cancelled = Column(Boolean, nullable=False, default=False)
    created_by = Column(BigInteger, nullable=False)
    created_by_name = Column(String(120), nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_by = Column(BigInteger, nullable=False)
    updated_by_name = Column(String(120), nullable=False)
    updated_at = Column(DateTime, nullable=False)


class WarehouseResupplyLogisticsEvent(Base):
    """Append-only correction history and stable UUID receipts."""

    __tablename__ = "warehouse_resupply_logistics_events"
    id = Column(_PK, primary_key=True, autoincrement=True)
    resolution_id = Column(BigInteger, nullable=False, index=True)
    shipment_id = Column(BigInteger, nullable=False)
    request_id = Column(String(36), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    action = Column(String(16), nullable=False)
    revision = Column(Integer, nullable=False)
    changed = Column(Boolean, nullable=False)
    actor_id = Column(BigInteger, nullable=False)
    actor_name = Column(String(120), nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    before_json = Column(_JSON)
    after_json = Column(_JSON, nullable=False)
    receipt_json = Column(_JSON, nullable=False)


class WarehouseReturnHandler(Base):
    """退货员名录 —— 云仓管理页维护,退货结论落定/填码时全员收飞书卡。

    与暂存位名录同模式:小表、无外键、name 是加人那刻的姓名快照。
    ⚠️ 没绑飞书映射的人收通知会被**静默 skip**(messages 逐人推只计数)——
       加人时把 feishu_ok 提示给管理页(见 add_return_handler)。
    """

    __tablename__ = "warehouse_return_handlers"

    id = Column(_PK, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, unique=True)
    name = Column(String(120), nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
