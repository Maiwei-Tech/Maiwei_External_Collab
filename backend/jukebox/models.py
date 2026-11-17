from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, JSON, String, UniqueConstraint

from database import Base


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class JukeboxRequest(Base):
    __tablename__ = "jukebox_requests"
    __table_args__ = (UniqueConstraint("user_id", "request_key", name="uq_jukebox_user_request"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    request_key = Column(String(36), nullable=False)
    employee_name = Column(String(60), nullable=False)
    song_id = Column(String(160), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    receipt = Column(JSON, nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    rejected_code = Column(String(80), nullable=True)
