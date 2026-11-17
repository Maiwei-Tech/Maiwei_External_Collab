from typing import List, Optional, Literal
from pydantic import BaseModel, Field

StoreStatus = Literal['active', 'archived']


class StoreBase(BaseModel):
    name: str
    code: Optional[str] = None
    platform: Optional[str] = None
    region: Optional[str] = None
    description: Optional[str] = None
    owner_user_id: Optional[int] = None
    status: StoreStatus = 'active'


class StoreCreate(StoreBase):
    user_ids: List[int] = Field(default_factory=list)


class StoreUpdate(StoreBase):
    user_ids: List[int] = Field(default_factory=list)


class UserMini(BaseModel):
    id: int
    username: str
    full_name: Optional[str] = None

    class Config:
        from_attributes = True


class StoreOut(StoreBase):
    id: int
    user_ids: List[int] = Field(default_factory=list)
    users: List[UserMini] = Field(default_factory=list)
    owner: Optional[UserMini] = None

    class Config:
        from_attributes = True


class UserStoreAssign(BaseModel):
    store_ids: List[int]
