"""impersonate.models — 管理员「以员工视角查看(impersonation / view-as)」审计表。

记录每一次 start / stop 以及 act-as 期间的每个写操作,actor=真实管理员、target=被查看员工。
安全合规要求:任何以员工身份产生的动作都能追溯到背后的真实管理员。
"""
from sqlalchemy import Column, Integer, String, DateTime, func
from database import Base


class ImpersonationAudit(Base):
    __tablename__ = "impersonation_audit"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    actor_id = Column(Integer, index=True, nullable=False)
    actor_username = Column(String(150))
    
    target_id = Column(Integer, index=True, nullable=False)
    target_username = Column(String(150))
    
    action = Column(String(20), nullable=False)
    
    method = Column(String(10))
    path = Column(String(500))
    ip = Column(String(64))
    created_at = Column(DateTime, server_default=func.now())
