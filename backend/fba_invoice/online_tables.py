"""在线发票资料业务表；仅由显式业务库迁移创建。"""
from sqlalchemy import BigInteger, Column, Index, Integer, JSON, MetaData, String, Table, UniqueConstraint
from fba_automation.tables import dt, string

metadata = MetaData()


def table(name, *columns):
    return Table(name, metadata, *columns, mysql_engine="InnoDB", mysql_charset="utf8mb4",
                 mysql_collate="utf8mb4_0900_ai_ci")


settings = table(
    "fba_invoice_source_settings", Column("id", Integer, primary_key=True),
    Column("version", Integer, nullable=False), Column("data", JSON, nullable=False),
    Column("updated_by", String(100), nullable=False), Column("updated_at", dt, nullable=False),
)
requests = table(
    "fba_invoice_material_request", Column("id", string(36), primary_key=True),
    Column("invoice_id", BigInteger, nullable=False), Column("invoice_attempt", Integer, nullable=False),
    Column("auto_job_id", string(36)), Column("owner_uid", string(64), nullable=False),
    Column("status", string(24), nullable=False), Column("payload", JSON, nullable=False),
    Column("resume_attempt", Integer), Column("requested_by", string(64)),
    Column("message_id", string(128)), Column("recipient_open_id", string(128)),
    Column("notification_state", string(24), nullable=False),
    Column("notification_attempts", Integer, nullable=False), Column("notification_until", dt),
    Column("notification_failures", Integer, nullable=False, server_default="0"),
    Column("notification_error", String(500)), Column("dispatch_until", dt),
    Column("created_at", dt, nullable=False), Column("updated_at", dt, nullable=False),
    UniqueConstraint("invoice_id", "invoice_attempt", name="uq_fba_invoice_material_attempt"),
    Index("ix_fba_invoice_material_queue", "status", "auto_job_id", "updated_at"),
    Index("ix_fba_invoice_material_notify", "notification_state", "updated_at"),
)
