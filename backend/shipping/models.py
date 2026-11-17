"""发货审批模块 — ORM 模型(shipping_orders / shipping_nodes / shipping_comments)。

与 todo/exam 同范式:空库由人工 bootstrap 按 ORM 建表；增量结构使用编号部署迁移。
"""
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Boolean, JSON, ForeignKey, Index
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class ShippingOrder(Base):
    """发货单 = 一条审批流程实例。"""
    __tablename__ = "shipping_orders"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    code = Column(String(32), unique=True, index=True)            
    title = Column(String(120), nullable=False, default="迈为亚马逊发货流程")

    
    store = Column(String(64), nullable=True)                     
    country = Column(String(40), nullable=True)                   
    ship_date = Column(String(20), nullable=True)                 
    transport = Column(String(40), nullable=True)                 
    first_leg_plan = Column(String(255), nullable=True)           
    with_battery = Column(Boolean, default=False, nullable=False)  
    erp_note = Column(Text, nullable=True)                        
    plan_files = Column(JSON, nullable=True)                      

    
    picker_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    pick_date = Column(DateTime, nullable=True)
    packer_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    pack_date = Column(DateTime, nullable=True)
    logistics_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    logi_date = Column(DateTime, nullable=True)
    ship_no = Column(String(64), nullable=True)                   

    
    status = Column(String(16), nullable=False, default="审批中")   
    current_node_id = Column(Integer, nullable=True)              
    creator_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    nodes = relationship(
        "ShippingNode", backref="order", cascade="all, delete-orphan",
        order_by="ShippingNode.seq, ShippingNode.id",
    )
    comments = relationship(
        "ShippingComment", backref="order", cascade="all, delete-orphan",
        order_by="ShippingComment.id",
    )

    __table_args__ = (
        Index("idx_shipping_status", "status"),
        Index("idx_shipping_creator", "creator_uid", "status"),
    )


class ShippingNode(Base):
    """审批节点记录(下单时按 flow.FLOW 预建全部,逐节点推进)。"""
    __tablename__ = "shipping_nodes"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    order_id = Column(Integer, ForeignKey("shipping_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    seq = Column(Integer, nullable=False, default=0)
    node_key = Column(String(32), nullable=False)
    node_name = Column(String(64), nullable=False)
    node_type = Column(String(16), nullable=False)               
    
    candidate_uids = Column(JSON, nullable=True)                 
    
    assignee_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    result = Column(String(16), nullable=False, default="未开始")   
    opinion = Column(Text, nullable=True)
    attachments = Column(JSON, nullable=True)                    
    acted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_shipnode_order_seq", "order_id", "seq"),
        Index("idx_shipnode_assignee", "assignee_uid", "result"),
    )


class ShippingComment(Base):
    """全文评论(对齐截图底部评论区)。"""
    __tablename__ = "shipping_comments"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    order_id = Column(Integer, ForeignKey("shipping_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    author_uid = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    text = Column(Text, nullable=True)
    attachments = Column(JSON, nullable=True)                    
    created_at = Column(DateTime, server_default=func.now())
