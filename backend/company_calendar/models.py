"""公司作息日历 —— 一天一行,且**只存例外**。"""
from sqlalchemy import Boolean, Column, Date, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from database import Base


class CompanyCalendarDay(Base):
    """表里查不到的日期按默认规则算(周末休息 / 周一至周五工作日)。

    这是刻意的:HR 只需要录节假日和调休补班,一年约 30 行而不是 365 行;
    更重要的是没人维护时日历依然正确,不会退化成一片空白。
    月历展示规则在前端 `utils/companyCalendar.ts`；服务端业务计算复用
    `company_calendar.rules`。查询端点仍只返回覆盖行，不补默认值。
    """

    __tablename__ = "company_calendar_days"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    day = Column(Date, nullable=False, unique=True, index=True)
    
    day_type = Column(String(16), nullable=False)
    note = Column(String(64), nullable=True)
    
    updated_by = Column(Integer, nullable=True)
    updated_by_name = Column(String(120), nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now())


class CalendarEvent(Base):
    """亚马逊运营事件，与公司工作日计算完全独立。"""

    __tablename__ = "company_calendar_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    seed_key = Column(String(160), unique=True, nullable=True)
    country = Column(String(2), nullable=False, index=True)
    year = Column(Integer, nullable=False, index=True)
    title = Column(String(120), nullable=False)
    kind = Column(String(16), nullable=False)
    date_status = Column(String(16), nullable=False)
    start_date = Column(Date, nullable=True, index=True)
    end_date = Column(Date, nullable=True)
    timing_note = Column(String(240), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    product_tags = Column(String(400), nullable=False, default="")
    source_url = Column(String(2000), nullable=True)
    reviewed_on = Column(Date, nullable=True)
    
    is_deleted = Column(Boolean, nullable=False, default=False)
    version = Column(Integer, nullable=False, default=1)
    updated_by = Column(Integer, nullable=True)
    updated_by_name = Column(String(120), nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
