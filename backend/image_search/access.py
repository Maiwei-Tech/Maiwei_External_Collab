"""Resolve field visibility from the current Portal directory in a short session."""
from __future__ import annotations

from fastapi import HTTPException

from auth.dependencies import get_current_user
from auth.dept_head import get_head_dept_ids
from auth.models import Department
from auth.utils import is_admin


def authenticate_search_access(token: str) -> bool:
    from database import SessionLocal

    with SessionLocal() as db:
        try:
            user = get_current_user(token=token, db=db)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=401,
                detail="无效的认证凭据",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        if is_admin(user) or get_head_dept_ids(user, db):
            return True

        departments = db.query(Department.id, Department.name, Department.parent_id).all()
        precision_ids = {
            department.id
            for department in departments
            if department.name == "亚马逊项目部" and department.parent_id is None
        }
        if len(precision_ids) != 1:
            return False
        while True:
            children = {
                department.id
                for department in departments
                if department.parent_id in precision_ids
            }
            if children <= precision_ids:
                break
            precision_ids.update(children)
        return any(department.id in precision_ids for department in user.departments)
