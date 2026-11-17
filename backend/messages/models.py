"""messages.models — 站内定向消息(管理员 → 全员/部门/指定用户)。

与 portal 的「发布公告(Announcement)」完全独立:公告是全员广播的 What's-New,
消息是可定向、可同步飞书、可选弹窗的站内通知。两套表 / 接口 / 组件互不影响。
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey, JSON
from sqlalchemy.sql import func
from database import Base


class Message(Base):
    """一条站内消息。recipient_type + recipient_ids 表达定向范围。"""
    __tablename__ = 'messages'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    title = Column(String(200), nullable=False)
    content = Column(Text, nullable=False)                 
    recipient_type = Column(String(10), nullable=False, default='all')  
    recipient_ids = Column(JSON, nullable=True)            
    popup = Column(Boolean, default=False, nullable=False)       
    push_feishu = Column(Boolean, default=False, nullable=False)  
    is_active = Column(Boolean, default=True, nullable=False)     
    publish_at = Column(DateTime, nullable=True)           
    feishu_pushed_at = Column(DateTime, nullable=True)     
    sender_id = Column(Integer, nullable=True)             
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class MessageRead(Base):
    """用户已读记录:存在即表示该用户已读该消息(跨设备,保证弹窗只弹一次)。"""
    __tablename__ = 'message_reads'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    message_id = Column(Integer, ForeignKey('messages.id', ondelete='CASCADE'), primary_key=True)
    read_at = Column(DateTime, server_default=func.now())
