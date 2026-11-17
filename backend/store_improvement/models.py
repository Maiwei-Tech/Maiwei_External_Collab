from sqlalchemy import Column, Integer, String, DateTime, JSON, UniqueConstraint
from database import Base


class ImprovementRecord(Base):
    """Append-only action/review revisions, with server-captured evidence."""
    __tablename__ = "store_improvement_records"
    __table_args__ = (UniqueConstraint("project", "record_key", "revision", name="uq_improvement_revision"),)
    id = Column(Integer, primary_key=True)
    project = Column(String(64), nullable=False, index=True)
    record_key = Column(String(64), nullable=False)
    revision = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False)
    request_id = Column(String(36), nullable=False, unique=True)
    author_id = Column(Integer, nullable=False)
    author_name = Column(String(100), nullable=False)
    payload = Column(JSON, nullable=False)
    evidence = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)
