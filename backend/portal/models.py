from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Boolean, ForeignKey, Table, UniqueConstraint
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


tool_dept_acl = Table(
    'tool_dept_acl',
    Base.metadata,
    Column('tool_id', Integer, ForeignKey('tools.id', ondelete='CASCADE'), primary_key=True),
    Column('department_id', Integer, ForeignKey('departments.id', ondelete='CASCADE'), primary_key=True),
)



tool_user_acl = Table(
    'tool_user_acl',
    Base.metadata,
    Column('tool_id', Integer, ForeignKey('tools.id', ondelete='CASCADE'), primary_key=True),
    Column('user_id', Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
)

dashboard_dept_acl = Table(
    'dashboard_dept_acl',
    Base.metadata,
    Column('dashboard_id', Integer, ForeignKey('dashboards.id', ondelete='CASCADE'), primary_key=True),
    Column('department_id', Integer, ForeignKey('departments.id', ondelete='CASCADE'), primary_key=True),
)

dashboard_user_acl = Table(
    'dashboard_user_acl',
    Base.metadata,
    Column('dashboard_id', Integer, ForeignKey('dashboards.id', ondelete='CASCADE'), primary_key=True),
    Column('user_id', Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
)


class IframeApp(Base):
    """嵌入应用注册表:管理员预先登记可被 iframe 嵌入的内/外部应用。

    工具(Tool)在 open_mode=iframe 时引用此表;newtab 模式下直接用 url 不需要此表。
    """
    __tablename__ = 'iframe_apps'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(100), nullable=False)            
    url = Column(String(500), nullable=False)             
    description = Column(String(255), nullable=True)
    verified = Column(Boolean, default=False, nullable=False)  
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class Tool(Base):
    """公司工具:菜单/工作台条目,按部门授权可见。"""
    __tablename__ = 'tools'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    url = Column(String(500), nullable=True)              
    iframe_app_id = Column(Integer, ForeignKey('iframe_apps.id', ondelete='SET NULL'), nullable=True)
    route = Column(String(200), nullable=True)            
    icon = Column(Text, nullable=True)                    
    category = Column(String(50), nullable=True, index=True)
    description = Column(String(255), nullable=True)
    sort = Column(Integer, default=0, nullable=False)
    pinned_to_menu = Column(Boolean, default=False, nullable=False)
    open_mode = Column(String(10), default='iframe', nullable=False)  
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    departments = relationship('Department', secondary=tool_dept_acl)
    users = relationship('User', secondary=tool_user_acl)
    iframe_app = relationship('IframeApp', foreign_keys=[iframe_app_id])


class Dashboard(Base):
    
    """BI 看板元数据:内部路由,按部门授权可见。"""
    __tablename__ = 'dashboards'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    route = Column(String(200), nullable=False)
    icon = Column(String(100), nullable=True)
    category = Column(String(50), nullable=True, index=True)
    description = Column(String(255), nullable=True)
    sort = Column(Integer, default=0, nullable=False)
    pinned_to_menu = Column(Boolean, default=False, nullable=False)  
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    departments = relationship('Department', secondary=dashboard_dept_acl)
    users = relationship('User', secondary=dashboard_user_acl)


class UserLink(Base):
    """用户自定义链接:仅创建者本人可见。"""
    __tablename__ = 'user_links'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    url = Column(String(500), nullable=False)
    icon = Column(Text, nullable=True)              
    sort = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, server_default=func.now())


class MenuDeptAcl(Base):
    """菜单可见性 ACL — 部门维度。

    一个菜单 → N 个可见部门;部门下所有员工都可见此菜单。
    无任何记录(且无对应 user ACL) → 默认仅 admin 可见。
    """
    __tablename__ = 'menu_dept_acl'

    menu_key = Column(String(50), primary_key=True)
    department_id = Column(Integer, ForeignKey('departments.id', ondelete='CASCADE'), primary_key=True)
    created_at = Column(DateTime, server_default=func.now())


class MenuUserAcl(Base):
    """菜单可见性 ACL — 用户维度。

    一个菜单 → N 个具体用户(精确到个人,作为部门 ACL 的补充)。
    """
    __tablename__ = 'menu_user_acl'

    menu_key = Column(String(50), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    created_at = Column(DateTime, server_default=func.now())


class MenuSetting(Base):
    """Admin-configurable display settings for registered portal menus."""
    __tablename__ = 'menu_settings'

    menu_key = Column(String(50), primary_key=True)
    display_label = Column(String(100), nullable=True)
    sort = Column(Integer, nullable=True)
    
    
    icon = Column(Text, nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class MenuRouteIcon(Base):
    """按动态路由 path 配的菜单图标。

    补 menu_settings 覆盖不到的那批侧栏子页 —— 它们没有权限注册表里的 menu key
    (可见性跟随父模块),所以挂不到 menu_settings 上。
    **只管图标,不参与任何可见性判定。**
    """
    __tablename__ = 'menu_route_icons'

    route = Column(String(200), primary_key=True)
    icon = Column(Text, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class UserHomepage(Base):
    """用户首页布局配置:hero 区 + 工作台卡片顺序。"""
    __tablename__ = 'user_homepages'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    layout_json = Column(Text, nullable=False, default='{}')
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class UserSetting(Base):
    """用户私有配置 KV:按 namespace 存任意 JSON,仅本人可读写。

    通用 per-user 设置存储(首个使用者:运营工具箱汇率配置,namespace=ops-toolbox.fx)。
    后端把 value 当不透明 JSON,不解释结构。
    """
    __tablename__ = 'user_settings'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    namespace = Column(String(64), primary_key=True)
    value_json = Column(Text, nullable=False, default='null')
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class Announcement(Base):
    """发布更新公告:管理员发布,用户进门户时弹一次 What's-New 弹窗。"""
    __tablename__ = 'announcements'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    version = Column(String(40), nullable=True)               
    title = Column(String(200), nullable=False)
    content = Column(Text, nullable=False)                    
    is_active = Column(Boolean, default=True, nullable=False)  
    publish_at = Column(DateTime, nullable=True)              
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class AnnouncementRead(Base):
    """用户已读公告记录:存在即表示该用户已看过该公告(保证只弹一次,跨设备生效)。"""
    __tablename__ = 'announcement_reads'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    announcement_id = Column(Integer, ForeignKey('announcements.id', ondelete='CASCADE'), primary_key=True)
    read_at = Column(DateTime, server_default=func.now())
