from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from database import get_db
from auth.models import User, RoleGroup, Role
from auth.schemas import (
    RoleCreate, RoleUpdate, RoleResponse, ApiResponse
)
from auth.utils import is_admin
from auth.dependencies import get_current_active_user, require_admin

router = APIRouter(prefix="/api/roles", tags=["角色管理"])


def wrap_response(data, msg: str = "success"):
    return ApiResponse(success=True, data=data, msg=msg)


@router.get("", response_model=ApiResponse[List[RoleResponse]])
def get_roles(
    role_group_id: int = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    query = db.query(Role)
    if role_group_id:
        query = query.filter(Role.role_group_id == role_group_id)
    roles = query.all()
    return wrap_response([RoleResponse.model_validate(r) for r in roles])


@router.post("")
def create_role(
    data: RoleCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    group = db.query(RoleGroup).filter(RoleGroup.id == data.role_group_id).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色组不存在"
        )
    
    existing = db.query(Role).filter(
        (Role.name == data.name) | (Role.code == data.code)
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="角色名称或代码已存在"
        )
    
    if data.is_default:
        db.query(Role).filter(Role.role_group_id == data.role_group_id).update({"is_default": False})
    
    new_role = Role(
        role_group_id=data.role_group_id,
        name=data.name,
        code=data.code,
        description=data.description,
        is_default=data.is_default
    )
    
    db.add(new_role)
    db.commit()
    db.refresh(new_role)
    
    return wrap_response(RoleResponse.model_validate(new_role))


@router.get("/{role_id}")
def get_role(
    role_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    role = db.query(Role).filter(Role.id == role_id).first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色不存在"
        )
    return wrap_response(RoleResponse.model_validate(role))


@router.put("/{role_id}")
def update_role(
    role_id: int,
    data: RoleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    role = db.query(Role).filter(Role.id == role_id).first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色不存在"
        )
    
    if data.name is not None:
        existing = db.query(Role).filter(
            Role.name == data.name,
            Role.id != role_id
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="角色名称已存在"
            )
        role.name = data.name
    
    if data.description is not None:
        role.description = data.description
    
    if data.is_default is not None:
        if data.is_default:
            db.query(Role).filter(
                Role.role_group_id == role.role_group_id,
                Role.id != role_id
            ).update({"is_default": False})
        role.is_default = data.is_default
    
    db.commit()
    db.refresh(role)
    
    return wrap_response(RoleResponse.model_validate(role))


@router.delete("/{role_id}")
def delete_role(
    role_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    role = db.query(Role).filter(Role.id == role_id).first()
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色不存在"
        )
    
    if role.users:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该角色下存在用户，无法删除"
        )
    
    db.delete(role)
    db.commit()
    
    return wrap_response(None, "删除成功")


