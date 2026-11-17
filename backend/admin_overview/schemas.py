"""admin_overview Pydantic schemas — 给员工权限总览页用。"""
from typing import List, Optional
from pydantic import BaseModel


class UserOverviewRow(BaseModel):
    """左栏列表项 — 轻量,只够展示员工 + 几个关键数字。"""
    id: int
    username: str
    full_name: str
    role_code: Optional[str] = None  
    dept_names: List[str]
    store_count: int
    alias_count: int
    is_dept_head: bool
    is_active: bool




class DeptInfo(BaseModel):
    id: int
    name: str
    is_head_here: bool  


class StoreInfo(BaseModel):
    id: int
    name: str
    platform: Optional[str] = None
    region: Optional[str] = None


class HeadExtension(BaseModel):
    """作为部门 head 能多看到什么 — 给前端展示"组长扩展能力"用。"""
    extra_member_count: int  
    extra_store_count: int   


class VisibleResourceRef(BaseModel):
    """可见的工具条目。via 标明命中渠道。"""
    id: int
    name: str
    via: str  


class UserBasic(BaseModel):
    id: int
    username: str
    full_name: str
    role_code: Optional[str] = None
    is_active: bool


class UserOverviewDetail(BaseModel):
    """单个员工的完整权限总览(右栏 detail)。"""
    user: UserBasic
    departments: List[DeptInfo]
    stores: List[StoreInfo]         
    aliases: List[str]              
    head_of_depts: List[DeptInfo]   
    head_extension: HeadExtension   
    visible_menus: List[str]        
    visible_tools: List[VisibleResourceRef]
