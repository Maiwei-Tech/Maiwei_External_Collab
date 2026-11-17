"""mwkj 专用 Core 表；仅显式迁移命令创建，不加入 Portal 主库 Base。"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Index, Integer, JSON, MetaData, String, Table, Text, UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME, VARCHAR

metadata = MetaData()
dt = DateTime().with_variant(DATETIME(fsp=6), "mysql")


def string(size):
    return String(size).with_variant(VARCHAR(size, collation="utf8mb4_0900_ai_ci"), "mysql")


def table(name, *columns):
    return Table(
        name, metadata, *columns, mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_0900_ai_ci",
    )


jobs = table(
    "fba_automation_job",
    Column("id", string(36), primary_key=True),
    Column("client_id", string(64), nullable=False),
    Column("serial_number", string(50), nullable=False),
    Column("instance_code", string(255)),
    Column("owner_feishu_uid", string(64)),
    Column("shop_name", string(64), nullable=False),
    Column("plan_fingerprint", string(64), nullable=False),
    Column("file_sha256", string(64), nullable=False),
    Column("filename", string(255), nullable=False),
    Column("plan_file", string(255), nullable=False),
    Column("inputs", JSON, nullable=False),
    Column("status", string(32), nullable=False),
    Column("step", string(80), nullable=False),
    Column("run_id", BigInteger, unique=True),
    Column("invoice_id", BigInteger, unique=True),
    Column("artifacts", JSON, nullable=False),
    Column("error_code", string(64)),
    Column("error_message", Text),
    Column("lock_active", Boolean, nullable=False),
    Column("version", Integer, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("lease_owner", string(64)),
    Column("lease_until", dt),
    Column("heartbeat_at", dt),
    Column("created_at", dt, nullable=False),
    Column("updated_at", dt, nullable=False),
    UniqueConstraint("shop_name", "plan_fingerprint", name="uq_fba_automation_plan"),
    Index("ix_fba_automation_queue", "status", "created_at"),
    Index("ix_fba_automation_lease", "status", "lease_until"),
    Index("ix_fba_automation_updated", "updated_at", "id"),
)
steps = table(
    "fba_automation_step",
    Column("id", string(36), primary_key=True),
    Column("job_id", string(36), nullable=False, index=True),
    Column("step_key", string(80), nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("state", string(24), nullable=False),
    Column("operation_id", string(100)),
    Column("request_hash", string(64)),
    Column("response", JSON),
    Column("created_at", dt, nullable=False),
    Column("updated_at", dt, nullable=False),
    UniqueConstraint("job_id", "step_key", "attempt", name="uq_fba_automation_step"),
)
events = table(
    "fba_automation_event",
    Column("id", string(36), primary_key=True),
    Column("job_id", string(36), index=True),
    Column("kind", string(20), nullable=False),
    Column("message", Text, nullable=False),
    Column("detail", JSON, nullable=False),
    Column("notify_state", string(20), nullable=False),
    Column("notify_attempts", Integer, nullable=False),
    Column("notify_owner", string(64)),
    Column("notify_until", dt),
    Column("created_at", dt, nullable=False),
    Index("ix_fba_automation_outbox", "notify_state", "notify_until", "created_at"),
)
deliveries = table(
    "fba_comment_delivery",
    Column("id", string(36), primary_key=True),
    Column("job_id", string(36)),
    Column("instance_code", string(255), nullable=False),
    Column("kind", string(12), nullable=False),
    Column("file_sha256", string(64), nullable=False),
    Column("state", string(24), nullable=False),
    Column("comment_id", string(64)),
    Column("marker", string(120)),
    Column("error_message", Text),
    Column("updated_at", dt, nullable=False),
    UniqueConstraint("instance_code", "kind", "file_sha256", name="uq_fba_comment_delivery"),
)
