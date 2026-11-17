from sqlalchemy import Column, DateTime, Integer, JSON, String, Text
from sqlalchemy.sql import func

from database import Base


class Scenario(Base):
    __tablename__ = "digital_work_ai_scenarios"
    code = Column(String(20), primary_key=True)
    version = Column(Integer, nullable=False, default=1)
    documents = Column(JSON, nullable=False)
    members = Column(JSON, nullable=False)
    created_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Record(Base):
    __tablename__ = "digital_work_ai_records"
    id = Column(Integer, primary_key=True, autoincrement=True)
    scenario_code = Column(String(20), nullable=False, index=True)
    step = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False)
    actor_id = Column(Integer, nullable=False)
    actor_name = Column(String(100), nullable=False)
    role = Column(String(20), nullable=False)
    outcome = Column(String(20), nullable=False)
    note = Column(Text, nullable=False)
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
