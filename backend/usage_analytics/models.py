"""usage_analytics.models — 用户使用埋点(仅页面访问)。

首次已登录页面及后续成功路由切换写一行。空库由显式 bootstrap 建表；
已有环境的结构变更走编号部署迁移，Web / Scheduler 启动不执行 DDL。
"""
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.sql import func

from database import Base


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=True, index=True)
    username = Column(String(100), nullable=True)
    path = Column(String(255), nullable=False)
    title = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)
