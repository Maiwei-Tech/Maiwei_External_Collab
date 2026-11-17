"""auth.models — 用户 / 部门 / 角色 ORM。

ACL 重构后,本模块只保留:
- User / Role / RoleGroup(角色只用 code,不再 JOIN 权限点)
- Department(含 head_user_ids JSON 标记部门组长)
- user_departments 多对多(多部门权威源)
- UserAlias(BI 数据匹配用,跟 ACL 无关)

删除的(僵尸):
- role_permissions / user_extra_permissions Tables — 配了无人读
- Permission / DataRule classes — 业务代码 0 处引用
"""
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Table, JSON, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base




user_departments = Table(
    'user_departments',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    Column('department_id', Integer, ForeignKey('departments.id', ondelete='CASCADE'), primary_key=True),
    Column('created_at', DateTime, server_default=func.now()),
)


class User(Base):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(100), nullable=False)
    phone = Column(String(20))   
    role_id = Column(Integer, ForeignKey('roles.id', ondelete='SET NULL'))
    
    
    
    department_id = Column(Integer, ForeignKey('departments.id', ondelete='SET NULL'))
    is_active = Column(Boolean, default=True, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    role = relationship('Role', back_populates='users')
    
    department = relationship('Department', back_populates='users', foreign_keys=[department_id])
    
    departments = relationship(
        'Department',
        secondary=user_departments,
        backref='member_users',
        lazy='selectin',
    )

    
    @property
    def department_ids(self):
        return [d.id for d in (self.departments or [])]


class Department(Base):
    __tablename__ = 'departments'
    __table_args__ = (
        UniqueConstraint('parent_id', 'name', name='uk_dept_parent_name'),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    parent_id = Column(Integer, ForeignKey('departments.id', ondelete='SET NULL'))
    description = Column(String(255))
    head_user_ids = Column(JSON, nullable=True)        
    visible_dept_ids = Column(JSON, nullable=True)     
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    parent = relationship('Department', remote_side=[id], backref='children')
    users = relationship('User', back_populates='department')


class UserAlias(Base):
    """用户的姓名别名(花名 / 英文名 / 飞书显示名),用于 BI 数据匹配。"""
    __tablename__ = 'user_aliases'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    alias = Column(String(60), primary_key=True)
    created_at = Column(DateTime, server_default=func.now())


class ProductDeveloperGrant(Base):
    """把「某个开发人名下的产品」单独授权给另一个人(运营工作台数据范围)。

    在此之前放宽产品可见范围只有两条路,都不精确:
    - 部门组长(`Department.head_user_ids`)→ 一给就是**全组**,还顺带拿到组长的一堆
      其它能力(美工端以组员身份查看、开发人下拉全组名单……);
    - `_PRODUCTS_FULL_SCOPE_USERS` 白名单 → 一给就是**全公司**。

    真实诉求往往是「A 休假/转岗,把他名下的品交给 B 代管」——只要一个人。本表就干这个:
    一行 = 一条「grantee 可以看/改 developer_name 名下的产品」。

    ★ developer 按**姓名字符串**存,不是 user_id:产品表(productList.product_developer /
      listing_product_master.developer)本来就只存姓名,整套 scope 也是按 full_name 比对的。
      离职的人账号会停用,但产品上仍挂着他的名字 —— 用 user_id 就接不上。
    """
    __tablename__ = 'product_developer_grants'
    __table_args__ = (
        UniqueConstraint('grantee_user_id', 'developer_name', name='uk_pdg_grantee_developer'),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    grantee_user_id = Column(
        Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    developer_name = Column(String(100), nullable=False)   
    granted_by = Column(String(100))                       
    note = Column(String(255))
    created_at = Column(DateTime, server_default=func.now())


class RoleGroup(Base):
    __tablename__ = 'role_groups'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False)
    code = Column(String(50), unique=True, nullable=False)
    description = Column(String(255))
    created_at = Column(DateTime, server_default=func.now())

    roles = relationship('Role', back_populates='role_group', cascade='all, delete-orphan')


class Role(Base):
    """角色。code="admin" 是全系统唯一的特殊值,其他 code 一律按普通员工处理。

    重构后不再 JOIN role_permissions — 权限完全靠部门/店铺/菜单 ACL 派生。
    保留 RoleGroup 作为分类工具(纯展示,无权限语义)。
    """
    __tablename__ = 'roles'

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    role_group_id = Column(Integer, ForeignKey('role_groups.id', ondelete='CASCADE'))
    name = Column(String(50), nullable=False)
    code = Column(String(50), nullable=False)
    description = Column(String(255))
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

    role_group = relationship('RoleGroup', back_populates='roles')
    users = relationship('User', back_populates='role')
