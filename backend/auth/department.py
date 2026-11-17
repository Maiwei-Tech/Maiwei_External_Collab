from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional
from database import get_db
from auth.models import User, Department
from auth.schemas import (
    DepartmentCreate, DepartmentUpdate, DepartmentResponse,
    DepartmentWithChildrenResponse, ApiResponse
)
from auth.dependencies import get_current_active_user, require_admin

router = APIRouter(prefix="/api/departments", tags=["部门管理"])


def wrap_response(data, msg: str = "success"):
    return ApiResponse(success=True, data=data, msg=msg)


def find_department_path(db: Session, path: str) -> Optional[Department]:
    """只查不创建版本 — 用于 sync-preview 等只读场景。
    路径不存在时返回 None(整段失配)。"""
    if not path:
        return None
    segments = [s.strip() for s in path.split('/') if s.strip()]
    if len(segments) <= 1:
        return None
    parent_id: Optional[int] = None
    current: Optional[Department] = None
    for seg in segments[1:]:
        existing = db.query(Department).filter(
            Department.name == seg,
            Department.parent_id == parent_id,
        ).first()
        if not existing:
            return None
        current = existing
        parent_id = current.id
    return current


def get_or_create_department_path(db: Session, path: str, _stats: Optional[dict] = None) -> Optional[Department]:
    """解析业务库的部门路径(用 '/' 分隔),逐级 find_or_create.

    约定:
      - 跳过第一段(公司名,如 "演示公司")
      - 余下逐级,每级按 (parent_id, name) 联合唯一查找
      - 空路径 / 只剩公司名 → 返回 None(用户不绑部门)
      - _stats 可选,传 dict 时 stats['created'] 会累加新建数

    Examples:
      "演示公司" → None
      "演示公司/亚马逊铺货项目部/演示业务组03" → 末级 Department(name='演示业务组03',parent='亚马逊铺货项目部')
    """
    if not path:
        return None
    segments = [s.strip() for s in path.split('/') if s.strip()]
    if len(segments) <= 1:
        return None  
    
    levels = segments[1:]

    parent_id: Optional[int] = None
    current: Optional[Department] = None

    for seg in levels:
        existing = db.query(Department).filter(
            Department.name == seg,
            Department.parent_id == parent_id,
        ).first()
        if existing:
            current = existing
        else:
            current = Department(name=seg, parent_id=parent_id)
            db.add(current)
            db.flush()  
            if _stats is not None:
                _stats['created'] = _stats.get('created', 0) + 1
        parent_id = current.id
    return current


@router.get("", response_model=ApiResponse[List[DepartmentResponse]])
def get_departments(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """获取部门列表"""
    departments = db.query(Department).offset(skip).limit(limit).all()
    return wrap_response(departments)


@router.get("/tree")
def get_department_tree(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import func
    from auth.models import user_departments

    departments = db.query(Department).all()
    
    member_counts = dict(
        db.query(
            user_departments.c.department_id,
            func.count(func.distinct(user_departments.c.user_id)),
        )
        .group_by(user_departments.c.department_id)
        .all()
    )

    def build_tree(parent_id: Optional[int]) -> List[DepartmentWithChildrenResponse]:
        result = []
        for dept in departments:
            if dept.parent_id == parent_id:
                children = build_tree(dept.id)
                result.append(DepartmentWithChildrenResponse(
                    id=dept.id,
                    name=dept.name,
                    parent_id=dept.parent_id,
                    description=dept.description,
                    children=children,
                    created_at=dept.created_at,
                    head_user_ids=dept.head_user_ids,
                    visible_dept_ids=dept.visible_dept_ids,
                    member_count=member_counts.get(dept.id, 0),
                ))
        return result

    return wrap_response(build_tree(None))


@router.get("/{department_id}/users")
def get_department_users(
    department_id: int,
    include_descendants: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """返回该部门下的员工列表。

    - include_descendants=True(默认):递归取所有子部门员工
    - include_descendants=False:仅取直接归属员工
    """
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(404, "部门不存在")

    dept_ids: List[int] = [department_id]
    if include_descendants:
        queue = [department_id]
        while queue:
            cur = queue.pop(0)
            children = db.query(Department.id).filter(Department.parent_id == cur).all()
            for (cid,) in children:
                dept_ids.append(cid)
                queue.append(cid)

    
    users = (
        db.query(User)
        .options(
            joinedload(User.department),
            joinedload(User.departments),
            joinedload(User.role),
        )
        .filter(User.departments.any(Department.id.in_(dept_ids)))
        .order_by(User.full_name)
        .all()
    )

    return wrap_response({
        "department": {
            "id": dept.id,
            "name": dept.name,
        },
        "include_descendants": include_descendants,
        "dept_count": len(dept_ids),
        "users": [
            {
                "id": u.id,
                "username": u.username,
                "full_name": u.full_name,
                "phone": u.phone,
                "is_active": u.is_active,
                "must_change_password": bool(getattr(u, "must_change_password", False)),
                
                "department": next(
                    (
                        {"id": d.id, "name": d.name}
                        for d in (u.departments or [])
                        if d.id in dept_ids
                    ),
                    {"id": u.department.id, "name": u.department.name} if u.department else None,
                ),
                "departments": [{"id": d.id, "name": d.name} for d in (u.departments or [])],
                "role": {
                    "id": u.role.id,
                    "name": u.role.name,
                    "code": u.role.code,
                } if u.role else None,
            }
            for u in users
        ],
    })


@router.get("/{department_id}")
def get_department(
    department_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """获取部门详情"""
    department = db.query(Department).filter(Department.id == department_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="部门不存在"
        )
    return wrap_response(DepartmentResponse.model_validate(department))


@router.post("", response_model=ApiResponse[DepartmentResponse])
def create_department(
    department: DepartmentCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin)
):
    """创建部门"""
    print(f"[DEBUG] Received department data: {department}")
    try:
        
        existing = db.query(Department).filter(
            Department.name == department.name,
            Department.parent_id == department.parent_id,
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="同级部门下已有同名部门"
            )

        if department.parent_id:
            parent = db.query(Department).filter(Department.id == department.parent_id).first()
            if not parent:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="上级部门不存在"
                )

        db_department = Department(
            name=department.name,
            parent_id=department.parent_id,
            description=department.description,
            head_user_ids=department.head_user_ids,
            visible_dept_ids=department.visible_dept_ids,
        )
        db.add(db_department)
        db.commit()
        db.refresh(db_department)
        return wrap_response(DepartmentResponse.model_validate(db_department))
    except Exception as e:
        print(f"[ERROR] create_department failed: {e}")
        raise


@router.put("/{department_id}")
def update_department(
    department_id: int,
    department: DepartmentUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin)
):
    """更新部门"""
    db_department = db.query(Department).filter(Department.id == department_id).first()
    if not db_department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="部门不存在"
        )
    
    if department.name is not None:
        db_department.name = department.name
    if department.description is not None:
        db_department.description = department.description
    if department.parent_id is not None:
        if department.parent_id == department_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能设置自己为上级部门"
            )
        db_department.parent_id = department.parent_id
    if department.head_user_ids is not None:
        db_department.head_user_ids = department.head_user_ids
    if department.visible_dept_ids is not None:
        db_department.visible_dept_ids = department.visible_dept_ids

    db.commit()
    db.refresh(db_department)
    return wrap_response(DepartmentResponse.model_validate(db_department))


@router.delete("/{department_id}")
def delete_department(
    department_id: int,
    cascade: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin)
):
    """删除部门。

    - 默认 (cascade=False):若下面有子部门或员工,返回 400 + 数量,前端可询问后改 cascade=True 重发
    - cascade=True:递归删除所有子部门,把直接归属的员工 department_id 置 NULL(员工保留)
    """
    department = db.query(Department).filter(Department.id == department_id).first()
    if not department:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="部门不存在"
        )

    
    descendant_ids: List[int] = []
    queue = [department_id]
    while queue:
        cur = queue.pop(0)
        children = db.query(Department.id).filter(Department.parent_id == cur).all()
        for (cid,) in children:
            descendant_ids.append(cid)
            queue.append(cid)

    all_dept_ids = [department_id] + descendant_ids
    
    user_count = db.query(User).filter(
        User.departments.any(Department.id.in_(all_dept_ids))
    ).count()
    child_count = len(descendant_ids)

    if not cascade:
        if child_count or user_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "msg": "该部门下还有子部门或员工",
                    "child_count": child_count,
                    "user_count": user_count,
                    "hint": "如确认级联删除,前端可再次发起请求并传 ?cascade=true",
                },
            )
    else:
        
        
        
        for did in reversed(descendant_ids):
            d = db.query(Department).get(did)
            if d:
                db.delete(d)

    db.delete(department)
    db.commit()
    return wrap_response(
        {"deleted_dept_count": 1 + child_count, "users_unassigned": user_count if cascade else 0},
        "删除成功"
    )
