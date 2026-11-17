"""Business-db tables only; never register these with the Portal ORM metadata.

All timestamps are UTC (naive DATETIME(6)); missing monetary values remain NULL.
Schema creation is explicit through `python -m amz_business_orders.migrate`.
"""
from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON,
    MetaData, Numeric, String, Table, Text, UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME

metadata = MetaData()
ID = BigInteger().with_variant(Integer, "sqlite")
UTC = DateTime().with_variant(DATETIME(fsp=6), "mysql")
MYSQL = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_0900_ai_ci")

orders = Table(
    "amz_business_orders", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    Column("seller_id", String(64), nullable=False),
    Column("marketplace_id", String(32), nullable=False),
    Column("amazon_order_id", String(32), nullable=False),
    Column("shop_name", String(128), nullable=False),
    Column("sid", String(64)),
    Column("purchased_at", UTC, nullable=False),
    Column("amazon_updated_at", UTC, nullable=False),
    Column("is_business_order", Boolean, nullable=False),
    Column("order_status", String(32)),
    Column("fulfilled_by", String(16)),
    Column("currency", String(3)),
    Column("order_total", Numeric(20, 6)),
    Column("programs", JSON, nullable=False),
    Column("first_synced_at", UTC, nullable=False),
    Column("last_synced_at", UTC, nullable=False),
    UniqueConstraint("seller_id", "marketplace_id", "amazon_order_id", name="uq_amz_biz_order"),
    Index("ix_amz_biz_shop_date", "sid", "purchased_at"),
    Index("ix_amz_biz_date", "purchased_at", "is_business_order"),
    Index("ix_amz_biz_amazon_order", "amazon_order_id"),
    **MYSQL,
)

items = Table(
    "amz_business_order_items", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    Column("order_id", ID, ForeignKey("amz_business_orders.id"), nullable=False),
    Column("amazon_order_item_id", String(64), nullable=False),
    Column("asin", String(20)),
    Column("seller_sku", String(256)),
    Column("title", Text),
    Column("quantity_ordered", Integer, nullable=False),
    Column("quantity_fulfilled", Integer),
    Column("quantity_unfulfilled", Integer),
    Column("currency", String(3)),
    Column("item_total", Numeric(20, 6)),
    Column("is_deleted", Boolean, nullable=False, default=False),
    Column("last_synced_at", UTC, nullable=False),
    UniqueConstraint("order_id", "amazon_order_item_id", name="uq_amz_biz_item"),
    Index("ix_amz_biz_item_asin", "asin"),
    Index("ix_amz_biz_item_sku", "seller_sku"),
    **MYSQL,
)

runs = Table(
    "amz_business_order_sync_runs", metadata,
    Column("id", ID, primary_key=True, autoincrement=True),
    Column("seller_id", String(64), nullable=False),
    Column("marketplace_id", String(32), nullable=False),
    Column("shop_name", String(128), nullable=False),
    Column("mode", String(16), nullable=False),
    Column("window_start", UTC, nullable=False),
    Column("window_end", UTC, nullable=False),
    Column("status", String(16), nullable=False),
    Column("pages", Integer, nullable=False, default=0),
    Column("orders_scanned", Integer, nullable=False, default=0),
    Column("business_orders_seen", Integer, nullable=False, default=0),
    Column("orders_written", Integer, nullable=False, default=0),
    Column("created_at", UTC, nullable=False),
    Column("started_at", UTC),
    Column("finished_at", UTC),
    Column("error_code", String(64)),
    Column("request_id", String(128)),
    Index("ix_amz_biz_run_shop", "seller_id", "marketplace_id", "created_at"),
    Index("ix_amz_biz_run_status", "status", "created_at"),
    **MYSQL,
)

states = Table(
    "amz_business_order_sync_state", metadata,
    Column("seller_id", String(64), primary_key=True),
    Column("marketplace_id", String(32), primary_key=True),
    Column("shop_name", String(128), nullable=False),
    Column("sid", String(64)),
    Column("region", String(2), nullable=False),
    Column("history_start", UTC, nullable=False),
    Column("backfill_until", UTC, nullable=False),
    Column("requested_until", UTC, nullable=False),
    Column("last_success_end", UTC),
    Column("status", String(16), nullable=False),
    Column("run_id", ID, ForeignKey("amz_business_order_sync_runs.id")),
    Column("mode", String(16)),
    Column("window_start", UTC),
    Column("window_end", UTC),
    Column("next_token", Text),
    Column("token_restarts", Integer, nullable=False, default=0),
    Column("failures", Integer, nullable=False, default=0),
    Column("next_attempt_at", UTC, nullable=False),
    
    Column("api_next_at", UTC),
    Column("last_error_code", String(64)),
    Column("updated_at", UTC, nullable=False),
    Index("ix_amz_biz_state_due", "status", "next_attempt_at"),
    Index("ix_amz_biz_state_quota", "seller_id", "region", "api_next_at"),
    **MYSQL,
)
