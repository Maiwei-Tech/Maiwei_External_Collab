"""严格管理员设置；通讯录与审批定义只读核验，绝不上传或创建审批。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
from requests import RequestException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from feishu.client import FeishuNotConfigured, _build_client
from feishu.user_map import get_feishu_uid
from restock_board import supply_dispatch_feishu as fs
from restock_board.supply_jobs import now_cn
from .models import ShippingApprovalSettings
from .settings import SOURCES, configured_sources, effective_settings, settings_row
from .history import router as history_router

router = APIRouter(prefix="/api/shipping-approval/admin", tags=["发货审批设置"])
router.include_router(history_router)


class OperatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    user_id: StrictInt = Field(gt=0)
    department_id: str = Field(min_length=1, max_length=100)
    direct_allowed: StrictBool


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt = Field(ge=0)
    enabled: StrictBool
    direct_exports_enabled: StrictBool
    enabled_sources: list[Literal["tracking", "merchandising", "restock", "stock_check"]] | None = Field(default=None, max_length=4)
    operators: list[OperatorInput] = Field(max_length=1000)

    @model_validator(mode="after")
    def unique_operators(self):
        if self.enabled_sources is not None:
            if len(self.enabled_sources) != len(set(self.enabled_sources)):
                raise ValueError("审批页面不能重复")
            if self.enabled and not self.enabled_sources:
                raise ValueError("开启审批前，请至少勾选一个页面")
            self.direct_exports_enabled = any(s != "tracking" for s in self.enabled_sources)
        if not self.enabled:
            self.direct_exports_enabled = False
        ids = [row.user_id for row in self.operators]
        if len(ids) != len(set(ids)):
            raise ValueError("提交人员不能重复")
        if self.enabled and self.direct_exports_enabled and not any(row.direct_allowed for row in self.operators):
            raise ValueError("开启直出审批前，请至少选择一名允许提交的人员")
        return self


def active_user(db, user_id):
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(422, "所选员工不存在或已停用，请移除后重新选择")
    return user


def departments_for(user):
    try:
        uid = get_feishu_uid(user.username)
    except Exception:
        raise HTTPException(503, "飞书账号映射暂时无法读取，请稍后重试") from None
    if not uid:
        raise HTTPException(422, f"{user.full_name}尚未匹配飞书账号，请先在员工管理同步通讯录")
    from lark_oapi.api.contact.v3 import GetDepartmentRequest, GetUserRequest

    
    try:
        client = _build_client(timeout=8)
        response = client.contact.v3.user.get(GetUserRequest.builder().user_id(uid)
                    .user_id_type("user_id").department_id_type("open_department_id").build())
        data = getattr(response.data, "user", None)
        if response.code != 0 or getattr(data, "user_id", None) != uid:
            raise HTTPException(503, "通讯录应用无法核验该员工，请管理员检查通讯录权限、可见范围和账号映射")
        department_ids = getattr(data, "department_ids", None)
        if department_ids is None:
            raise HTTPException(503, "通讯录应用未返回部门信息，请管理员检查组织架构读取权限和通讯录可见范围")
        result = []
        for department_id in dict.fromkeys(department_ids):
            if department_id in ("0", "od-0"):
                continue
            response = client.contact.v3.department.get(GetDepartmentRequest.builder()
                        .department_id(department_id).department_id_type("open_department_id").build())
            dep = getattr(response.data, "department", None)
            if (response.code != 0 or getattr(dep, "open_department_id", None) != department_id
                    or not getattr(dep, "name", None)):
                raise HTTPException(503, "通讯录应用未返回完整部门信息，请管理员检查部门读取权限和可见范围")
            result.append({"id": department_id, "name": dep.name})
        if not result:
            raise HTTPException(503, f"飞书未返回{user.full_name}的可用部门，请管理员核对员工所属部门和通讯录可见范围")
        return result
    except FeishuNotConfigured:
        raise HTTPException(503, "门户通讯录应用尚未配置，请管理员检查通讯录集成配置") from None
    except (RequestException, ValueError):
        raise HTTPException(503, "飞书部门读取失败，请稍后重新读取；当前设置未改变") from None


def output(db):
    row = settings_row(db, required=True)
    cfg = effective_settings(db)
    allowed = {str(i) for i in cfg.get("direct_export_user_ids", [])}
    departments = cfg.get("operator_departments", {})
    names = cfg.get("operator_department_names", {})
    users = db.query(User).options(selectinload(User.departments)).order_by(User.full_name, User.id).all()
    return {
        "version": row.version if row else 0,
        "enabled": bool(cfg.get("enabled")), "direct_exports_enabled": bool(cfg.get("direct_exports_enabled")),
        "enabled_sources": configured_sources(cfg),
        "approval_name": cfg.get("approval_name", ""), "approval_code": cfg.get("approval_code", ""),
        "operators": [{"user_id": int(uid), "department_id": departments.get(uid, ""),
                       "department_name": names.get(uid, ""), "direct_allowed": uid in allowed}
                      for uid in sorted(set(departments) | allowed, key=int)],
        "users": [{"id": u.id, "name": u.full_name, "active": u.is_active,
                   "departments": [{"id": d.id, "name": d.name} for d in u.departments],
                   "department": " / ".join(d.name for d in u.departments) or "未分配部门"} for u in users],
        "updated_at": row.updated_at if row else None,
        "updated_by": next((u.full_name for u in users if row and u.id == row.updated_by), None),
    }


@router.get("/settings")
def get_settings(response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return output(db)


@router.get("/operators/{user_id}/departments")
def get_departments(user_id: int, response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return departments_for(active_user(db, user_id))


@router.put("/settings")
def save_settings(body: SettingsInput, response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    row = settings_row(db, required=True)
    if (row.version if row else 0) != body.version:
        raise HTTPException(409, "设置已被其他管理员修改，请重新加载后核对")
    previous = effective_settings(db)
    if (row.version if row else 0) != body.version:
        raise HTTPException(409, "设置已被其他管理员修改，请重新加载后核对")
    old_departments = previous.get("operator_departments", {})
    old_names = previous.get("operator_department_names", {})
    selected = body.enabled_sources
    if selected is None:
        
        
        keep_scope = not body.enabled or body.direct_exports_enabled == bool(previous.get("direct_exports_enabled"))
        selected = configured_sources(previous if keep_scope else body.model_dump(exclude_none=True))
    selected = [source for source in SOURCES if source in selected]
    if body.enabled and not selected:
        raise HTTPException(422, "开启审批前，请至少勾选一个页面")
    if body.enabled and any(s != "tracking" for s in selected) and not any(o.direct_allowed for o in body.operators):
        raise HTTPException(422, "开启直出审批前，请至少选择一名允许提交的人员")
    
    activating = body.enabled and (not previous.get("enabled") or
                 bool(set(selected) - set(configured_sources(previous))))
    access = None
    if activating:
        access = fs.token()
        fs.definition(access, previous.get("approval_code", ""))
    departments, names, allowed = {}, {}, []
    for item in body.operators:
        uid = str(item.user_id)
        changed = item.department_id != old_departments.get(uid, "")
        newly_allowed = item.direct_allowed and uid not in {str(i) for i in previous.get("direct_export_user_ids", [])}
        if changed or newly_allowed or activating:
            employee = active_user(db, item.user_id)
            choices = {d["id"]: d["name"] for d in departments_for(employee)}
            if item.department_id not in choices:
                raise HTTPException(422, f"{employee.full_name}不属于所选飞书部门，请重新读取并选择")
            names[uid] = choices[item.department_id]
        departments[uid] = item.department_id
        names.setdefault(uid, old_names.get(uid, item.department_id))
        if item.direct_allowed:
            if body.enabled and body.direct_exports_enabled:
                active_user(db, item.user_id)
            allowed.append(item.user_id)
    payload = dict(enabled=body.enabled, enabled_sources=selected,
                   direct_exports_enabled=body.enabled and any(s != "tracking" for s in selected),
                   direct_export_user_ids=allowed, operator_departments=departments, operator_department_names=names)
    if row is None:
        row = ShippingApprovalSettings(id=1, version=1)
    else:
        row.version += 1
    row.payload, row.updated_by, row.updated_at = payload, user.id, now_cn()
    db.add(row)
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "设置已被其他管理员修改，请重新加载后核对") from None
    return output(db)
