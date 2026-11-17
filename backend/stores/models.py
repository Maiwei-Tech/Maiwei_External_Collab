"""
店铺(Store)+ 用户-店铺权限(UserStoreAcl)。
后续 BI / 数据范围控制将通过 stores.acl.get_user_visible_store_ids() 接入。
"""
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, ForeignKey, Table
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base



user_store_acl = Table(
    'user_store_acl',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    Column('store_id', Integer, ForeignKey('stores.id', ondelete='CASCADE'), primary_key=True),
    Column('created_at', DateTime, server_default=func.now()),
)


class Store(Base):
    """店铺(跨境电商场景:Amazon / eBay / Shopee / TikTok / 独立站 ...)"""
    __tablename__ = 'stores'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(120), nullable=False)            
    code = Column(String(50), nullable=True, index=True)  
    platform = Column(String(40), nullable=True, index=True)  
    region = Column(String(40), nullable=True, index=True)    
    description = Column(String(500), nullable=True)
    owner_user_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    status = Column(String(10), default='active', nullable=False)  
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    
    owner = relationship('User', foreign_keys=[owner_user_id])
    
    users = relationship('User', secondary=user_store_acl, lazy='selectin')
