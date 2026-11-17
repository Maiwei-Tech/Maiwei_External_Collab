"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Integer, JSON, Numeric, String, Text, func,
)

from database import Base


class PurchaseWarehouseFlowNode(Base):
    """收货/质检/组装/入库/出库各节点记录。

    记录粒度 = 一个物流单 + 一个采购子项(caigoudan.id) + 一个 SKU + 一个节点。
    source_row_id 对应 caigoudan.id,是天然唯一粒度(同 SKU 多批由不同 caigoudan.id 区分)。
    """

    __tablename__ = "purchase_warehouse_flow_nodes"

    id = Column(BigInteger, primary_key=True, autoincrement=True)

    
    source_table = Column(String(64), nullable=False, default="caigoudan")
    source_row_id = Column(BigInteger)              
    order_sn = Column(String(255))
    custom_order_sn = Column(String(255))
    purchase_order_id = Column(String(255))
    purchase_order_sn = Column(String(255))
    item_id = Column(BigInteger)
    product_id = Column(BigInteger)
    product_name = Column(String(255))
    sku = Column(String(255))
    fnsku = Column(String(255))
    msku = Column(Text)
    supplier_id = Column(BigInteger)
    supplier_name = Column(String(255))
    warehouse_id = Column(BigInteger)               
    warehouse_name = Column(String(255))            
    logistics_company = Column(String(255))
    logistics_order_no = Column(String(255))

    
    node_code = Column(String(32), nullable=False)  
    node_name = Column(String(64), nullable=False)
    node_status = Column(String(32), nullable=False, default="pending")
    attempt_no = Column(Integer, nullable=False, default=1)
    is_current = Column(Boolean, nullable=False, default=True)

    
    quantity_expected = Column(Integer)
    quantity_actual = Column(Integer)
    quantity_exception = Column(Integer, nullable=False, default=0)
    shelf_code = Column(String(128))

    
    remark = Column(Text)
    exception_type = Column(String(64))
    exception_detail = Column(Text)
    size_remark = Column(Text)
    attachments_json = Column(JSON, nullable=False, default=list)  

    
    handler_user_id = Column(BigInteger)
    handler_name = Column(String(255))
    handler_department_id = Column(BigInteger)
    handler_department_name = Column(String(255))
    reviewer_user_id = Column(BigInteger)
    reviewer_name = Column(String(255))

    
    package_fee = Column(Numeric(12, 2))
    package_fee_currency = Column(String(16))
    stock_in_fee = Column(Numeric(12, 2))
    stock_in_fee_currency = Column(String(16))
    fee_remark = Column(Text)

    
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_by = Column(BigInteger)
    created_by_name = Column(String(255))
    updated_by = Column(BigInteger)
    updated_by_name = Column(String(255))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    extra_json = Column(JSON, nullable=False, default=dict)  


class PurchaseWarehouseSkuShelf(Base):
    """SKU ↔ 货架关系,支撑入库上架提示与出库拣货提示。"""

    __tablename__ = "purchase_warehouse_sku_shelves"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    sku = Column(String(255), nullable=False)
    fnsku = Column(String(255))
    product_name = Column(String(255))

    warehouse_id = Column(BigInteger)
    warehouse_name = Column(String(255))
    shelf_code = Column(String(128), nullable=False)
    shelf_label = Column(String(255))

    is_primary = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    capacity_quantity = Column(Integer)
    current_quantity = Column(Integer)
    remark = Column(Text)

    created_by = Column(BigInteger)
    created_by_name = Column(String(255))
    updated_by = Column(BigInteger)
    updated_by_name = Column(String(255))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    extra_json = Column(JSON, nullable=False, default=dict)
