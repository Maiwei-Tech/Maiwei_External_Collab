"""See the collaboration README for environment and data scope."""
from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, JSON, String, UniqueConstraint, Index

from database import Base


class TransitParam(Base):
    """兜底时效(门到可售 P80,天)。样本不足时用它;运营核对过的口径,改表不发版。"""
    __tablename__ = "restock_chain_transit_params"
    site = Column(String(8), primary_key=True)
    channel = Column(String(8), primary_key=True)
    days = Column(Integer, nullable=False)
    note = Column(String(255))
    updated_at = Column(DateTime, nullable=False)


class TransitStat(Base):
    """See the collaboration README for environment and data scope."""
    __tablename__ = "restock_chain_transit_stats"
    site = Column(String(8), primary_key=True)
    channel = Column(String(8), primary_key=True)
    calc_date = Column(Date, primary_key=True)
    p50 = Column(Integer)
    p80 = Column(Integer)
    samples = Column(Integer, nullable=False)
    window = Column(String(8), nullable=False)  
    computed_at = Column(DateTime, nullable=False)


class PurchaseCycle(Base):
    """采购周期(下单 → 国内仓收齐),按领星本地 SKU,跨店共用。

    生效:manual_days > adopted_days > 默认 7 天。suggested_* 只是建议,不自动生效。
    """
    __tablename__ = "restock_chain_purchase_cycle"
    sku = Column(String(128), primary_key=True)
    suggested_days = Column(Integer)
    suggested_level = Column(String(16))  
    suggested_samples = Column(Integer)
    suggested_from = Column(Date)
    suggested_to = Column(Date)
    suggested_at = Column(DateTime)
    manual_days = Column(Integer)
    adopted_days = Column(Integer)
    updated_by = Column(String(64))
    updated_at = Column(DateTime)


class CalendarEvent(Base):
    """需求高峰、春节停工 / 停发、海外假期。kind 见 calc.STOP_KINDS 与 'demand_peak' / 'foreign_holiday'。"""
    __tablename__ = "restock_chain_calendar_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(24), nullable=False)
    site = Column(String(8))
    name = Column(String(64), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    ly_start = Column(Date)
    ly_end = Column(Date)
    deal_lead_days = Column(Integer, nullable=False, default=0)
    keywords = Column(JSON, nullable=False, default=list)
    note = Column(String(255))


class ProductEvent(Base):
    """一个 offer 参不参加一个需求事件:系统判定 + 运营纠正(纠正优先,夜间任务不覆盖)。"""
    __tablename__ = "restock_chain_product_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    sid = Column(String(32), nullable=False)
    asin = Column(String(32), nullable=False)
    seller_sku = Column(String(128), nullable=False)
    event_id = Column(Integer, nullable=False)
    auto_join = Column(Boolean, nullable=False, default=False)
    basis = Column(String(16), nullable=False)  
    ly_peak_week = Column(Integer)
    ly_baseline = Column(Float)
    ly_peak_units = Column(Integer)
    judged_at = Column(DateTime, nullable=False)
    override_join = Column(Boolean)
    override_reason = Column(String(255))
    override_by = Column(String(64))
    override_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("sid", "asin", "seller_sku", "event_id", name="uq_restock_chain_product_event"),)


class ChainResult(Base):
    """每天一份的链路结果;inputs_json 存当天输入,详情页拿它 + 最新参数实时重算。"""
    __tablename__ = "restock_chain_results"
    sid = Column(String(32), primary_key=True)
    asin = Column(String(32), primary_key=True)
    seller_sku = Column(String(128), primary_key=True)
    store = Column(String(100), nullable=False)
    site = Column(String(8))
    local_sku = Column(String(128))
    product_name = Column(String(255))
    inputs_json = Column(JSON, nullable=False)
    result_json = Column(JSON, nullable=False)
    deadline = Column(Date)
    channel = Column(String(8))
    kind = Column(String(8))  
    target_event_id = Column(Integer)
    snapshot_date = Column(Date, nullable=False)
    computed_at = Column(DateTime, nullable=False)
    __table_args__ = (Index("ix_restock_chain_results_local_sku", "local_sku"),)
