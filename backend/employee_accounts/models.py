"""员工账号分发(owner-centric):一条记录 = 一个员工的一个外部网站账号。"""
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


class EmployeeAccount(Base):
    __tablename__ = "employee_accounts"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    owner_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(120), nullable=False)            
    login_url = Column(String(500), nullable=True)       
    username = Column(String(200), nullable=False)        
    password = Column(String(500), nullable=False)        
    notes = Column(Text, nullable=True)                   
    sort = Column(Integer, default=0, nullable=False)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    owner = relationship("User", foreign_keys=[owner_user_id])
    creator = relationship("User", foreign_keys=[created_by])
