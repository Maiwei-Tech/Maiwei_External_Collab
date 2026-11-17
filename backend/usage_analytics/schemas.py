"""usage_analytics.schemas — 埋点上报入参 + 使用情况聚合响应。"""
from typing import List, Literal, Optional

from pydantic import BaseModel


class TrackEventIn(BaseModel):
    path: str
    title: Optional[str] = None
    collection_version: Literal[1, 2] = 1


class KpiBlock(BaseModel):
    active_today: int       
    views_today: int        
    active_7d: int          
    users_total_seen: int   


class TrendPoint(BaseModel):
    date: str               
    views: int
    active_users: int


class TopPage(BaseModel):
    path: str
    title: Optional[str] = None
    views: int


class UserActivityRow(BaseModel):
    user_id: Optional[int] = None
    username: Optional[str] = None
    views: int
    active_days: int
    last_active: Optional[str] = None
    top_path: Optional[str] = None


class UsageSummary(BaseModel):
    days: int
    kpi: KpiBlock
    trend: List[TrendPoint]
    top_pages: List[TopPage]
    user_activity: List[UserActivityRow]


class UserIdentity(BaseModel):
    user_id: Optional[int] = None
    username: Optional[str] = None


class UsageEventRow(BaseModel):
    user_id: Optional[int] = None
    username: Optional[str] = None
    path: str
    title: Optional[str] = None
    created_at: Optional[str] = None


class UserDetailKpi(BaseModel):
    views: int
    active_days: int
    last_active: Optional[str] = None
    page_count: int


class UserTrendPoint(BaseModel):
    date: str
    views: int


class UsageUserDetail(BaseModel):
    days: int
    user: UserIdentity
    kpi: UserDetailKpi
    trend: List[UserTrendPoint]
    top_pages: List[TopPage]
    recent_events: List[UsageEventRow]


class PageIdentity(BaseModel):
    path: str
    title: Optional[str] = None


class PageDetailKpi(BaseModel):
    views: int
    active_users: int
    last_active: Optional[str] = None
    active_days: int


class TopUser(BaseModel):
    user_id: Optional[int] = None
    username: Optional[str] = None
    views: int
    last_active: Optional[str] = None


class UsagePageDetail(BaseModel):
    days: int
    page: PageIdentity
    kpi: PageDetailKpi
    trend: List[TrendPoint]
    top_users: List[TopUser]
    recent_events: List[UsageEventRow]


class FrequentShortcut(BaseModel):
    type: str
    id: int
    name: str
    icon: Optional[str] = None
    route: str
    views: int
    last_visited: Optional[str] = None
