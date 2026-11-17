"""文件触发交付队列；DDL 只由 deployment_migrations 执行。"""
from sqlalchemy import Column, DateTime, Integer, String, Text, Index

from database import Base


class YingdaoFileTask(Base):
    __tablename__ = "yingdao_file_tasks"

    task_id = Column(String(36), primary_key=True)
    instance_id = Column(String(128), nullable=False)
    serial_number = Column(String(20), nullable=False)
    status = Column(String(16), nullable=False, default="queued")
    worker_id = Column(String(128), nullable=False)
    actor_user_id = Column(String(128), nullable=True)
    actor_open_id = Column(String(128), nullable=False, default="")
    creator_app_id = Column(String(128), nullable=False, default="")
    creator_tenant_key = Column(String(128), nullable=False, default="")
    actor_name = Column(String(255), nullable=False, default="")
    creator_portal_user_id = Column(Integer, nullable=True)
    source = Column(String(64), nullable=False)
    delivery_store = Column(String(255), nullable=False, default="")
    initiator = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, nullable=False)
    available_at = Column(DateTime, nullable=False)
    lease_token = Column(String(64), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=False, default="")

    __table_args__ = (
        Index("ix_yingdao_file_tasks_delivery", "worker_id", "status", "available_at"),
        Index("ix_yingdao_file_tasks_serial", "serial_number"),
    )
