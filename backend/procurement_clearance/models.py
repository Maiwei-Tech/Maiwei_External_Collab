"""Conversion indexes live in Portal DB; workbook snapshots live on the data disk."""
from sqlalchemy import Column, DateTime, Integer, String, JSON, Index, LargeBinary
from sqlalchemy.dialects.mysql import LONGBLOB
from database import Base


class ClearanceConversion(Base):
    __tablename__ = "procurement_clearance_conversions"
    id = Column(String(36), primary_key=True)
    user_id = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True))
    status = Column(String(16), nullable=False)
    inventory_name = Column(String(255), nullable=False)
    prices_name = Column(String(255), nullable=False)
    inventory_sha256 = Column(String(64), nullable=False)
    prices_sha256 = Column(String(64), nullable=False)
    overrides = Column(JSON, nullable=False)
    summary = Column(JSON, nullable=False)
    files = Column(JSON, nullable=False)
    issues_count = Column(Integer, nullable=False)
    error = Column(String(1000), nullable=False)
    __table_args__ = (Index("ix_clearance_owner_created", "user_id", "created_at"),)


class ClearanceDownloadTicket(Base):
    __tablename__ = "procurement_clearance_download_tickets"
    token_hash = Column(String(64), primary_key=True)
    user_id = Column(Integer, nullable=False)
    conversion_id = Column(String(36), nullable=False)
    file_key = Column(String(20), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class ClearanceLiveItem(Base):
    __tablename__ = "clearance_live_items"
    id = Column(String(64), primary_key=True)
    warehouse = Column(String(100), nullable=False, index=True)
    sku = Column(String(255), nullable=False, index=True)
    
    active = Column(Integer, nullable=False)
    inventory = Column(JSON, nullable=False)
    plan = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False)
    fee = Column(JSON, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class ClearancePlanRevision(Base):
    __tablename__ = "clearance_plan_revisions"
    item_id = Column(String(64), primary_key=True)
    version = Column(Integer, primary_key=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)


class ClearanceLiveSync(Base):
    __tablename__ = "clearance_live_sync"
    id = Column(Integer, primary_key=True)
    payload = Column(JSON, nullable=False)


class ClearanceReview(Base):
    __tablename__ = "procurement_clearance_reviews"
    conversion_id = Column(String(36), primary_key=True)
    file_key = Column(String(20), primary_key=True)
    owner_id = Column(Integer, nullable=False, index=True)
    version = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    payload = Column(JSON, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class ClearanceAssignment(Base):
    __tablename__ = "procurement_clearance_assignments"
    id = Column(String(36), primary_key=True)
    conversion_id = Column(String(36), nullable=False, index=True)
    file_key = Column(String(20), nullable=False)
    group_name = Column(String(100), nullable=False)
    user_id = Column(Integer, nullable=False, index=True)
    owner_id = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    version = Column(Integer, nullable=False)
    notification = Column(String(20), nullable=False)
    notification_note = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ix_clearance_assignment_group", "conversion_id", "file_key", "group_name", "user_id", unique=True),)


class ClearanceDailyResource(Base):
    __tablename__ = "clearance_daily_resources"
    id = Column(String(100), primary_key=True)
    kind = Column(String(30), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    content = Column(LargeBinary().with_variant(LONGBLOB(), "mysql"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False)
