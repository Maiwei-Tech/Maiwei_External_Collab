"""External logistics credentials, bounded counters and safe audit records."""
from sqlalchemy import Boolean, Column, DateTime, Index, Integer, JSON, String
from database import Base


class LogisticsClient(Base):
    __tablename__ = 'logistics_query_clients'
    id = Column(String(36), primary_key=True)
    name = Column(String(100), nullable=False)
    key_hash = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False)
    daily_limit = Column(Integer, nullable=False)
    quota_day = Column(String(10), nullable=False)
    issued = Column(Integer, nullable=False)
    minute_limit = Column(Integer, nullable=False)
    minute_start = Column(DateTime)
    minute_count = Column(Integer, nullable=False)
    created_by = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class LogisticsCall(Base):
    __tablename__ = 'logistics_query_calls'
    __table_args__ = (Index('ix_logistics_call_client_time', 'client_id', 'started_at'),
                      Index('ix_logistics_call_active_time', 'finished_at', 'started_at'))
    id = Column(String(36), primary_key=True)
    client_id = Column(String(36), nullable=False)
    cache_key = Column(String(64), nullable=False)
    carrier = Column(String(120), nullable=False)
    tracking = Column(String(100), nullable=False)
    status = Column(String(24), nullable=False)
    source = Column(String(16))
    provider_calls = Column(Integer, nullable=False)
    http_status = Column(Integer)
    error_kind = Column(String(40))
    queried_at = Column(String(40))
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime)


class LogisticsAdminEvent(Base):
    __tablename__ = 'logistics_query_admin_events'
    __table_args__ = (Index('ix_logistics_event_cache_time', 'cache_key', 'recorded_at'),)
    id = Column(String(36), primary_key=True)
    actor_id = Column(Integer, nullable=False)
    action = Column(String(32), nullable=False)
    client_id = Column(String(36))
    cache_key = Column(String(64))
    payload = Column(JSON, nullable=False)
    recorded_at = Column(DateTime, nullable=False)
