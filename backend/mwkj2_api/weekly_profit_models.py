"""Portal-only read model for the responsible dashboard's weekly governance block."""
from sqlalchemy import Column, Date, DateTime, Integer, JSON, String
from database import Base


class WeeklyProfitSnapshot(Base):
    __tablename__ = 'puhuo_weekly_profit_snapshot'
    id = Column(Integer, primary_key=True)
    as_of = Column(Date, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    payload = Column(JSON, nullable=False, default=dict)
    state = Column(String(16), nullable=False)
    attempted_at = Column(DateTime, nullable=False)
    error = Column(String(200), nullable=True)
