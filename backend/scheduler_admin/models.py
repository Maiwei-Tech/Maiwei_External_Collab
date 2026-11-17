from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from database import Base


class SchedulerJobSetting(Base):
    __tablename__ = "scheduler_job_settings"

    job_id = Column(String(80), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=True)
    trigger_type = Column(String(20), nullable=False)
    interval_minutes = Column(Integer, nullable=True)
    cron_day = Column(String(40), nullable=True)
    cron_day_of_week = Column(String(40), nullable=True)
    cron_hour = Column(Integer, nullable=True)
    cron_minute = Column(Integer, nullable=True)
    run_on_startup = Column(Boolean, nullable=False, default=False)
    extra_json = Column(Text, nullable=False, default="{}")
    updated_by_id = Column(Integer, nullable=True)
    updated_by_name = Column(String(100), nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class SchedulerRuntimeStatus(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "scheduler_runtime_status"

    job_id = Column(String(80), primary_key=True)
    registered = Column(Boolean, nullable=False, default=False)
    next_run_iso = Column(String(40), nullable=True)
    updated_at = Column(DateTime, nullable=False)


class SchedulerJobRunLog(Base):
    __tablename__ = "scheduler_job_run_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(80), nullable=False, index=True)
    status = Column(String(20), nullable=False, index=True)
    started_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
    finished_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    message = Column(String(500), nullable=True)
    details_json = Column(Text, nullable=False, default="{}")

