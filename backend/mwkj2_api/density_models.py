"""Daily shop facts, published atomically; never reconstructed from today's listings."""
from sqlalchemy import Column, Date, DateTime, JSON, String
from database import Base


class DensitySnapshot(Base):
    __tablename__ = 'mwkj2_density_daily_snapshot'
    as_of = Column(Date, primary_key=True)
    captured_at = Column(DateTime, nullable=False)
    recipe = Column(String(32), nullable=False)
    stores = Column(JSON, nullable=False)
