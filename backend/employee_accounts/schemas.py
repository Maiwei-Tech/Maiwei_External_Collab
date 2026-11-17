from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


class EmployeeAccountOut(BaseModel):
    id: int
    owner_user_id: int
    owner_name: str
    name: str
    login_url: Optional[str] = None
    username: str
    notes: Optional[str] = None
    sort: int
    created_at: datetime
    updated_at: datetime


class EmployeeAccountPasswordOut(BaseModel):
    password: str


class EmployeeAccountCreate(BaseModel):
    owner_user_id: int
    name: str = Field(..., min_length=1, max_length=120)
    login_url: Optional[str] = Field(None, max_length=500)
    username: str = Field(..., min_length=1, max_length=200)
    password: str = Field(..., min_length=1, max_length=500)
    notes: Optional[str] = None
    sort: int = 0


class EmployeeAccountUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    login_url: Optional[str] = Field(None, max_length=500)
    username: Optional[str] = Field(None, min_length=1, max_length=200)
    password: Optional[str] = Field(None, max_length=500)  
    notes: Optional[str] = None
    sort: Optional[int] = None


class EmployeeAccountListResponse(BaseModel):
    items: List[EmployeeAccountOut]
    total: int


class EmployeeAccountBulkCreate(BaseModel):
    """批量分发:同一个账号信息分发给 N 个员工(每人独立一份记录)。"""
    owner_user_ids: List[int] = Field(..., min_items=1)
    name: str = Field(..., min_length=1, max_length=120)
    login_url: Optional[str] = Field(None, max_length=500)
    username: str = Field(..., min_length=1, max_length=200)
    password: str = Field(..., min_length=1, max_length=500)
    notes: Optional[str] = None
    sort: int = 0


class EmployeeAccountBulkCreateResponse(BaseModel):
    created: int
    ids: List[int]


class EmployeeAccountBulkDelete(BaseModel):
    ids: List[int] = Field(..., min_items=1)


class EmployeeAccountBulkDeleteResponse(BaseModel):
    deleted: int
