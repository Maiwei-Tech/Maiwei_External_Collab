from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from database import get_db
from auth.models import User, RoleGroup, Role
from auth.schemas import (
    RoleGroupCreate, RoleGroupUpdate, RoleGroupResponse, RoleGroupWithRolesResponse,
    ApiResponse
)
from auth.utils import is_admin
from auth.dependencies import get_current_active_user, require_admin

router = APIRouter(prefix="/api/role-groups", tags=["角色组管理"])


def wrap_response(data, msg: str = "success"):
    return ApiResponse(success=True, data=data, msg=msg)


@router.get("", response_model=ApiResponse[List[RoleGroupWithRolesResponse]])
def get_role_groups(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    role_groups = db.query(RoleGroup).all()
    return wrap_response([RoleGroupWithRolesResponse.model_validate(rg) for rg in role_groups])


@router.post("", response_model=ApiResponse[RoleGroupResponse], status_code=status.HTTP_201_CREATED)
def create_role_group(
    data: RoleGroupCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    existing = db.query(RoleGroup).filter(
        (RoleGroup.name == data.name) | (RoleGroup.code == data.code)
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="角色组名称或代码已存在"
        )

    new_group = RoleGroup(
        name=data.name,
        code=data.code,
        description=data.description
    )

    db.add(new_group)
    db.commit()
    db.refresh(new_group)

    return wrap_response(RoleGroupResponse.model_validate(new_group))


@router.get("/{group_id}")
def get_role_group(
    group_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    group = db.query(RoleGroup).filter(RoleGroup.id == group_id).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色组不存在"
        )
    return wrap_response(RoleGroupWithRolesResponse.model_validate(group))


@router.put("/{group_id}")
def update_role_group(
    group_id: int,
    data: RoleGroupUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    group = db.query(RoleGroup).filter(RoleGroup.id == group_id).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色组不存在"
        )

    if data.name is not None:
        existing = db.query(RoleGroup).filter(
            RoleGroup.name == data.name,
            RoleGroup.id != group_id
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="角色组名称已存在"
            )
        group.name = data.name

    if data.description is not None:
        group.description = data.description

    db.commit()
    db.refresh(group)

    return wrap_response(RoleGroupResponse.model_validate(group))


@router.delete("/{group_id}")
def delete_role_group(
    group_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    group = db.query(RoleGroup).filter(RoleGroup.id == group_id).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="角色组不存在"
        )

    if group.roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该角色组下存在角色，无法删除"
        )

    db.delete(group)
    db.commit()

    return wrap_response(None, "删除成功")
