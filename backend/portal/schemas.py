from typing import Any, List, Optional, Literal, Union
from datetime import datetime
from pydantic import BaseModel, Field, model_validator



class IframeAppBase(BaseModel):
    name: str
    url: str
    description: Optional[str] = None
    verified: bool = False


class IframeAppCreate(IframeAppBase):
    pass


class IframeAppUpdate(IframeAppBase):
    pass


class IframeAppOut(IframeAppBase):
    id: int

    class Config:
        from_attributes = True



class ToolBase(BaseModel):
    name: str
    url: Optional[str] = None
    iframe_app_id: Optional[int] = None
    route: Optional[str] = None                
    icon: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    sort: int = 0
    pinned_to_menu: bool = False
    open_mode: Literal['iframe', 'newtab', 'internal'] = 'iframe'


class ToolCreate(ToolBase):
    department_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)


class ToolUpdate(ToolBase):
    department_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)


class ToolOut(ToolBase):
    id: int
    department_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)

    class Config:
        from_attributes = True



class ViewerOut(BaseModel):
    user_id: int
    full_name: str
    username: str
    role_code: Optional[str] = None
    via: Literal["admin", "user_acl", "dept_acl"]
    store_count: int     
    alias_count: int     
    is_dept_head: bool
    
    
    scope_empty: bool



class MenuItemOut(BaseModel):
    key: str
    label: str
    default_label: str
    display_label: str = ""
    icon: str = ""
    sort: int
    default_sort: int
    acl_managed: bool = True
    department_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)
    parent_key: Optional[str] = None
    
    
    route: Optional[str] = None
    visibility_mode: Literal["public", "module", "inherit", "restricted"] = "module"
    surface: Literal["navigation", "capability"] = "navigation"
    grantable: bool = True
    system_condition: Optional[str] = None
    permission_notes: str = ""
    covered_by_parent_grant: bool = False
    
    render_group: Optional[str] = None


class MenuRouteIconUpdate(BaseModel):
    """{路由 path: 图标}。值为空串 = 清掉覆盖,回到路由定义里的默认图标。"""
    icons: dict[str, Optional[str]] = Field(default_factory=dict)


class MenuAclUpdate(BaseModel):
    display_label: Optional[str] = None
    icon: Optional[str] = None
    sort: Optional[int] = None
    department_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)



class MoveRequest(BaseModel):
    
    
    
    neighbor_id: int



class UserLinkBase(BaseModel):
    name: str
    url: str
    icon: Optional[str] = None
    sort: int = 0


class UserLinkCreate(UserLinkBase):
    pass


class UserLinkUpdate(UserLinkBase):
    pass


class UserLinkOut(UserLinkBase):
    id: int
    user_id: int

    class Config:
        from_attributes = True



class LayoutItem(BaseModel):
    
    type: Literal['tool', 'user_link', 'menu']
    id: int = 0
    path: Optional[str] = None


class HeroConfig(BaseModel):
    type: Literal['metrics', 'none'] = 'metrics'
    id: Optional[int] = None


class HomepageLayout(BaseModel):
    hero: HeroConfig = Field(default_factory=HeroConfig)
    shortcuts: List[LayoutItem] = Field(default_factory=list)
    show_frequent: bool = True

    @model_validator(mode="before")
    @classmethod
    def discard_retired_dashboard_items(cls, value):
        
        
        if not isinstance(value, dict):
            return value
        value = dict(value)
        shortcuts = value.get("shortcuts", [])
        if isinstance(shortcuts, list):
            value["shortcuts"] = [
                item for item in shortcuts
                if not isinstance(item, dict) or item.get("type") != "dashboard"
            ]
        if isinstance(value.get("hero"), dict) and value["hero"].get("type") == "dashboard":
            value["hero"] = {"type": "metrics", "id": None}
        return value



class UserSettingBody(BaseModel):
    value: Any = None   



class AnnouncementBase(BaseModel):
    title: str
    content: str
    version: Optional[str] = None
    is_active: bool = True
    publish_at: Optional[datetime] = None  


class AnnouncementCreate(AnnouncementBase):
    pass


class AnnouncementUpdate(AnnouncementBase):
    pass


class AnnouncementOut(AnnouncementBase):
    id: int
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True



class AnnouncementReadUser(BaseModel):
    user_id: int
    username: str
    full_name: Optional[str] = None
    read_at: Optional[datetime] = None  


class AnnouncementReadsOut(BaseModel):
    announcement_id: int
    total: int
    read_count: int
    unread_count: int
    read: List[AnnouncementReadUser]
    unread: List[AnnouncementReadUser]
