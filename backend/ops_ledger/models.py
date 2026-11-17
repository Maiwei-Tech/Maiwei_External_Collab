"""响应账本工单:洞察→行动追踪的统一契约(P1 两源:铺货预警/备货缺货)。

一张工单回答五个问题:对象是谁(object_key)/归属人(owner_name)/何时发出(issued_at,
依据是什么(evidence 快照)/时限(deadline_at)/响应到哪一级(status)。
status: pending(未响应) → acknowledged(已表态) → acted(已行动),只前进不回退;
逾期不落库,读取时按 deadline_at 与 status 现算,避免每天补写状态。
"""
from datetime import datetime

from sqlalchemy import Column, Date, DateTime, Integer, JSON, String, UniqueConstraint

from database import Base


class LedgerTicket(Base):
    __tablename__ = "ops_ledger_tickets"
    __table_args__ = (
        UniqueConstraint("source", "object_key", "week_start", name="uq_ops_ledger_ticket"),
    )

    id = Column(Integer, primary_key=True)
    source = Column(String(24), nullable=False, index=True)      
    object_key = Column(String(64), nullable=False)              
    owner_name = Column(String(64), nullable=False, default="")  
    week_start = Column(Date, nullable=False, index=True)        
    issued_at = Column(DateTime, nullable=False)
    deadline_at = Column(DateTime, nullable=False)
    status = Column(String(16), nullable=False, default="pending")
    responded_at = Column(DateTime, nullable=True)
    evidence = Column(JSON, nullable=True)                       
    response_note = Column(String(500), nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=datetime.now)
