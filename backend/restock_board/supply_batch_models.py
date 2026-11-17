"""运营保存的备货工作批次；引用已有任务，不重复生成需求。"""
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, String

from database import Base


class RestockTrackBatch(Base):
    __tablename__ = "restock_track_batches"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    include_backlog = Column(Boolean, nullable=False)
    store_name = Column(String(100), nullable=False, default="")
    owner_name = Column(String(64), nullable=False, default="")
    created_by = Column(Integer, nullable=False)
    created_by_name = Column(String(64), nullable=False)
    request_key = Column(String(36), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False)
    archived_at = Column(DateTime)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (Index("ix_restock_track_batches_creator", "created_by", "created_at"),)


class RestockTrackBatchItem(Base):
    __tablename__ = "restock_track_batch_items"

    batch_id = Column(Integer, ForeignKey("restock_track_batches.id"), primary_key=True)
    task_id = Column(Integer, ForeignKey("restock_track_tasks.id"), primary_key=True, index=True)
    priority = Column(String(8), nullable=False, default="正常")
    note = Column(String(1000), nullable=False, default="")
    updated_at = Column(DateTime, nullable=False)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}
