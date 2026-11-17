"""Portal-owned immutable tickets and Excel attachments; no external output directory."""
from sqlalchemy import Column, Integer, String, Date, DateTime, JSON, LargeBinary
from database import Base


class SupplyTicket(Base):
    __tablename__ = "restock_portal_tickets"
    id = Column(Integer, primary_key=True)
    request_key = Column(String(80), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    owner_id = Column(Integer, nullable=False)
    sid = Column(String(32), nullable=False, index=True)
    store = Column(String(100), nullable=False)
    plan_date = Column(Date, nullable=False)
    status = Column(String(24), nullable=False)
    payload = Column(JSON, nullable=False)
    file_data = Column(LargeBinary, nullable=False)
    file_hash = Column(String(64), nullable=False)
    instance_code = Column(String(64))
    created_at = Column(DateTime, nullable=False)
