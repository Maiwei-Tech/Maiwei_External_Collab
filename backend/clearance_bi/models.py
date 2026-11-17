"""清退平台 BI —— 周记录表。一行 = 一个平台的一周。

三个平台(eMAG / Temu / SHEIN)的库存来源都只有「当天的值」:业务库 `cangku` 没有日期列,
NAS 上的三份平台库存文件也是当天覆盖写。所以「库存消耗」没有任何现成来源,只能由门户
每周定时把三个平台的销量 / 平台仓 / 本地仓存成一行,历史周就此积累;消耗 = 上周合计库存 − 本周。
"""
from sqlalchemy import Column, Date, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from database import Base


class ClearancePlatformWeekly(Base):
    __tablename__ = "clearance_platform_weekly"
    __table_args__ = (
        
        UniqueConstraint("platform", "week_start", name="uq_clearance_platform_week"),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    platform = Column(String(16), nullable=False, index=True)
    
    week_start = Column(Date, nullable=False, index=True)
    week_end = Column(Date, nullable=False)

    
    
    sales_qty = Column(Integer, nullable=True)
    
    
    sales_days = Column(Integer, nullable=True)
    
    sales_note = Column(String(200), nullable=True)

    
    platform_stock = Column(Integer, nullable=True)
    
    
    platform_stock_note = Column(String(400), nullable=True)

    
    local_stock = Column(Integer, nullable=True)
    local_stock_note = Column(String(200), nullable=True)

    
    stat_date = Column(Date, nullable=False)
    collected_at = Column(DateTime, nullable=False, server_default=func.now())
    
    status = Column(String(16), nullable=False, default="ok")
    
    error = Column(String(1000), nullable=True)
