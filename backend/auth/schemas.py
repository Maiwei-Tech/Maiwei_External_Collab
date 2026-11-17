from pydantic import BaseModel, Field
from typing import Optional, List, Generic, TypeVar
from datetime import datetime


T = TypeVar('T')


class ApiResponse(BaseModel, Generic[T]):
    success: bool
    data: T
    msg: str


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: "UserResponse"


class DepartmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    parent_id: Optional[int] = None
    description: Optional[str] = None
    head_user_ids: Optional[List[int]] = None
    visible_dept_ids: Optional[List[int]] = None


class DepartmentUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    parent_id: Optional[int] = None
    description: Optional[str] = None
    head_user_ids: Optional[List[int]] = None
    visible_dept_ids: Optional[List[int]] = None


class DepartmentResponse(BaseModel):
    id: int
    name: str
    parent_id: Optional[int]
    description: Optional[str]
    head_user_ids: Optional[List[int]] = None
    visible_dept_ids: Optional[List[int]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DepartmentWithChildrenResponse(BaseModel):
    id: int
    name: str
    parent_id: Optional[int]
    description: Optional[str]
    children: List["DepartmentWithChildrenResponse"] = []
    created_at: datetime
    
    
    
    head_user_ids: Optional[List[int]] = None
    visible_dept_ids: Optional[List[int]] = None
    member_count: int = 0  

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=6)
    full_name: str = Field(..., min_length=1, max_length=100)
    phone: str = Field(..., min_length=1, max_length=20)
    role_id: int
    
    department_ids: List[int] = Field(default_factory=list)
    
    department_id: Optional[int] = None
    is_active: bool = True


class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role_id: Optional[int] = None
    department_ids: Optional[List[int]] = None  
    department_id: Optional[int] = None          
    is_active: Optional[bool] = None


class DepartmentMini(BaseModel):
    id: int
    name: str
    
    is_head_here: Optional[bool] = None

    class Config:
        from_attributes = True


class UserResponse(BaseModel):
    id: int
    username: str
    full_name: str
    phone: Optional[str] = None
    role_id: Optional[int]
    department_id: Optional[int] = None         
    department_ids: List[int] = Field(default_factory=list)
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class UserWithRoleResponse(BaseModel):
    id: int
    username: str
    full_name: str
    phone: Optional[str] = None
    role: Optional["RoleResponse"]
    
    department: Optional[DepartmentResponse]
    
    departments: List[DepartmentMini] = Field(default_factory=list)
    is_active: bool
    created_at: datetime
    
    is_dept_head: bool = False
    head_dept_ids: List[int] = Field(default_factory=list)
    must_change_password: bool = False

    class Config:
        from_attributes = True


class RoleGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    code: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = None


class RoleGroupUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50)
    description: Optional[str] = None


class RoleGroupResponse(BaseModel):
    id: int
    name: str
    code: str
    description: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


class RoleGroupWithRolesResponse(BaseModel):
    id: int
    name: str
    code: str
    description: Optional[str]
    roles: List["RoleResponse"]
    created_at: datetime

    class Config:
        from_attributes = True


class RoleCreate(BaseModel):
    role_group_id: int
    name: str = Field(..., min_length=1, max_length=50)
    code: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = None
    is_default: bool = False


class RoleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50)
    description: Optional[str] = None
    is_default: Optional[bool] = None


class RoleResponse(BaseModel):
    id: int
    role_group_id: Optional[int]
    name: str
    code: str
    description: Optional[str]
    is_default: bool
    created_at: datetime

    class Config:
        from_attributes = True


TokenResponse.model_rebuild()
UserWithRoleResponse.model_rebuild()
RoleGroupWithRolesResponse.model_rebuild()
DepartmentWithChildrenResponse.model_rebuild()
