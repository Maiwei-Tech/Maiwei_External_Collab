"""Business MySQL metadata; only the explicit migration creates these tables."""
from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, JSON, MetaData, String, Table
from sqlalchemy.dialects.mysql import DATETIME


metadata = MetaData()
INTEGER = BigInteger().with_variant(Integer, "sqlite")
UTC = DateTime().with_variant(DATETIME(fsp=6), "mysql")
MYSQL = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_0900_ai_ci")

products = Table(
    "erp_product_info", metadata,
    Column("sku", String(64), primary_key=True),
    Column("product_id", INTEGER),
    Column("is_combo", Boolean, nullable=False),
    Column("combo_product_list", JSON, nullable=False),
    Column("raw_json", JSON, nullable=False),
    Column("source_product_row_id", INTEGER, nullable=False),
    Column("source_product_update_time", INTEGER),
    Column("synced_at", UTC, nullable=False),
    **MYSQL,
)

states = Table(
    "erp_product_info_sync_state", metadata,
    Column("sync_key", String(80), primary_key=True),
    Column("last_started_at", UTC, nullable=False),
    Column("last_success_at", UTC),
    Column("status", String(16), nullable=False),
    Column("candidate_count", Integer, nullable=False),
    Column("synced_count", Integer, nullable=False),
    Column("batch_count", Integer, nullable=False),
    Column("failed_batch_count", Integer, nullable=False),
    Column("error_code", String(64)),
    Column("updated_at", UTC, nullable=False),
    **MYSQL,
)
