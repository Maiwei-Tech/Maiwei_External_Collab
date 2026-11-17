"""See the collaboration README for environment and data scope."""
from sqlalchemy import Boolean, Column, Date, DateTime, Index, Integer, JSON, String, UniqueConstraint

from database import Base


class RestockTrackTask(Base):
    """补货任务：一个铺货店铺的一个产品（sid + ASIN + Seller SKU）的一次补货缺口。"""
    __tablename__ = "restock_track_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    sid = Column(String(32), nullable=False)
    store_name = Column(String(100), nullable=False)
    asin = Column(String(32), nullable=False)
    seller_sku = Column(String(128), nullable=False)
    local_sku = Column(String(128))
    product_name = Column(String(255))
    owner_user_id = Column(Integer)
    owner_name = Column(String(64))
    opened_at = Column(DateTime, nullable=False)
    due_at = Column(DateTime)
    initial_stock = Column(Boolean, nullable=False, default=False)
    category = Column(String(16), nullable=False)
    open_reason = Column(String(16), nullable=False)
    urgency = Column(String(16), nullable=False)
    stockout_seen = Column(Boolean, nullable=False, default=False)
    stockout_date = Column(Date)
    alert_kinds = Column(JSON, nullable=False)
    system_json = Column(JSON, nullable=False)
    latest_json = Column(JSON, nullable=False)
    decision = Column(String(16))
    decision_json = Column(JSON)
    purchase_stage = Column(String(24))
    purchase_due_at = Column(DateTime)
    purchase_json = Column(JSON)
    ship_stage = Column(String(24))
    ship_due_at = Column(DateTime)
    ship_json = Column(JSON)
    
    
    chain_deadline = Column(Date)
    chain_channel = Column(String(8))
    chain_kind = Column(String(8))
    status = Column(String(24), nullable=False)
    responsibility = Column(String(16), nullable=False)
    closed_at = Column(DateTime)
    close_reason = Column(String(32))
    not_needed_since = Column(Date)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}
    trial_action_id = Column(String(36))
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)

    __table_args__ = (
        
        Index("uq_restock_track_tasks_open_offer", "sid", "asin", "seller_sku", unique=True,
              postgresql_where=closed_at.is_(None), sqlite_where=closed_at.is_(None)),
        Index("ix_restock_track_tasks_owner_status", "owner_user_id", "status"),
        Index("ix_restock_track_tasks_status_due", "status", "due_at"),
    )


class RestockTrackLink(Base):
    """任务关联到的单据：采购计划 / 采购单 / 发货审批（生成器的票在阶段 3 接入）。"""
    __tablename__ = "restock_track_links"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, nullable=False, index=True)
    doc_type = Column(String(16), nullable=False)
    doc_key = Column(String(64), nullable=False)
    qty = Column(Integer)
    match_method = Column(String(16), nullable=False)
    detail = Column(JSON, nullable=False)
    confirmed_by = Column(Integer)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)

    __table_args__ = (UniqueConstraint("task_id", "doc_type", "doc_key", name="uq_restock_track_links_doc"),)


class RestockTrackEvent(Base):
    """事件流水，只追加：开 / 状态变化 / 关闭 / 重开 / 决定。"""
    __tablename__ = "restock_track_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, nullable=False, index=True)
    event_type = Column(String(16), nullable=False)
    before_json = Column(JSON)
    after_json = Column(JSON)
    actor = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False)


class RestockTrackDailyStat(Base):
    """每日统计：卡点报表的趋势从这里读，任务后续变化不改写历史。同一天重跑先删后写。"""
    __tablename__ = "restock_track_daily_stats"

    id = Column(Integer, primary_key=True, autoincrement=True)
    stat_date = Column(Date, nullable=False, index=True)
    sid = Column(String(32), nullable=False)
    owner_user_id = Column(Integer)
    status = Column(String(24), nullable=False)
    responsibility = Column(String(16), nullable=False)
    count = Column(Integer, nullable=False)


class RestockTrackRun(Base):
    """每次运行一行：页头的「数据日期、最近一次跑完的时间、数据源到没到」从这里读。"""
    __tablename__ = "restock_track_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_date = Column(Date, nullable=False, index=True)
    trigger = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False)
    snapshot_date = Column(Date)
    snapshot_generated_at = Column(DateTime)
    summary = Column(JSON)
    error = Column(String(500))
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime)
