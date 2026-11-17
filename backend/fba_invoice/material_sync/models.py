"""Portal 主库同步控制、执行记录和基线；仅显式迁移创建。"""
from sqlalchemy import Column, DateTime, Integer, JSON, String, UniqueConstraint

from database import Base


class SyncSettings(Base):
    __tablename__ = "fba_material_sync_settings"
    id = Column(Integer, primary_key=True)
    version = Column(Integer, nullable=False)
    data = Column(JSON, nullable=False)
    updated_by = Column(String(100), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    lease_owner = Column(String(36))
    lease_until = Column(DateTime(timezone=True))
    fence = Column(Integer, nullable=False, default=0, server_default="0")


class SyncRun(Base):
    __tablename__ = "fba_material_sync_runs"
    __table_args__ = (UniqueConstraint("department", "scheduled_day", name="uq_fba_material_sync_day"),)
    id = Column(String(36), primary_key=True)
    department = Column(String(50), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    status = Column(String(24), nullable=False, index=True)
    actor = Column(String(100), nullable=False)
    settings_version = Column(Integer, nullable=False)
    source_version = Column(Integer)
    fence = Column(Integer)
    summary = Column(JSON, nullable=False)
    error = Column(String(500))
    created_at = Column(DateTime(timezone=True), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    scheduled_day = Column(String(10), index=True)


class SyncBaseline(Base):
    __tablename__ = "fba_material_sync_baselines"
    scope = Column(String(64), primary_key=True)
    sku = Column(String(250), primary_key=True)
    data = Column(JSON, nullable=False)
    run_id = Column(String(36), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class SyncReceipt(Base):
    __tablename__ = "fba_material_sync_receipts"
    scope = Column(String(64), primary_key=True)
    sku = Column(String(250), primary_key=True)
    field = Column(String(30), primary_key=True)
    side = Column(String(10), nullable=False)
    state = Column(String(20), nullable=False)
    before_value = Column(JSON)
    after_value = Column(JSON)
    run_id = Column(String(36), nullable=False)
    fence = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


TABLES = [m.__table__ for m in (SyncSettings, SyncRun, SyncBaseline, SyncReceipt)]
