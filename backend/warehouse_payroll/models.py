from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, String, Text

from database import Base


class PayrollViewer(Base):
    __tablename__ = "warehouse_temp_payroll_viewers"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    granted_name = Column(String(100), nullable=False)


class PayrollRun(Base):
    __tablename__ = "warehouse_temp_payroll_runs"
    id = Column(Integer, primary_key=True)
    request_id = Column(String(36), nullable=False, unique=True)
    week_start = Column(Date, nullable=False, index=True)
    
    active_week_start = Column(Date, unique=True)
    status = Column(String(20), nullable=False, default="queued")
    creator_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime)
    updated_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime)
    progress = Column(JSON, nullable=False, default=dict)
    result_json = Column(JSON)
    error = Column(Text, nullable=False, default="")
