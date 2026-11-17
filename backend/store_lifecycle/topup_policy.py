"""Department-based top-up approvals maintained by portal administrators."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm.exc import StaleDataError

from auth.dependencies import require_admin
from auth.dept_head import get_head_dept_ids
from auth.models import Department, User, user_departments
from database import get_db
from feishu.user_map import get_feishu_uid
from . import expense_feishu as fs
from .expense_models import TopupPolicy, now

router = APIRouter(prefix="/topup-policy", dependencies=[Depends(require_admin)])


class DepartmentRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    portal_id: PositiveInt
    native_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class PolicyEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    director_user_id: PositiveInt | None = None
    departments: list[DepartmentRule] = Field(max_length=300)


def mapped_uid(user):
    try:
        uid = get_feishu_uid(user.username)
    except SQLAlchemyError:
        raise HTTPException(503, "员工通讯录暂时无法读取，请稍后重试") from None
    if not uid or uid.startswith(("ou_", "on_", "od-")):
        raise HTTPException(409, "所选员工缺少有效的飞书账号，请在门户员工管理同步通讯录")
    return uid


def directory_department(data):
    native, opened = data.get("department_id"), data.get("open_department_id")
    if (not isinstance(native, str) or not native or native == "0" or native.startswith("od-")
            or not isinstance(opened, str) or not opened or not data.get("name")
            or (data.get("status") or {}).get("is_deleted")):
        return None
    return {"native_id": native, "open_id": opened, "name": data["name"],
            "parent_id": data.get("parent_department_id")}


@router.get("/directory")
def directory(page_token: str | None = Query(default=None, max_length=2048)):
    params = {"department_id_type": "department_id", "fetch_child": "true", "page_size": 50}
    if page_token:
        params["page_token"] = page_token
    data = fs.transport.call("GET", "/contact/v3/departments/0/children", fs.transport.token(),
                             params=params).get("data", {})
    if not isinstance(data.get("items"), list) or (data.get("has_more") and not data.get("page_token")):
        raise HTTPException(503, "飞书部门列表不完整，请检查应用通讯录权限")
    options = [item for row in data["items"] if (item := directory_department(row))]
    return {"items": options, "next": data.get("page_token") if data.get("has_more") else None}


@router.get("")
def read_policy(db=Depends(get_db)):
    policy = db.get(TopupPolicy, 1)
    people = dict(db.query(User.id, User.full_name).filter(User.is_active.is_(True)).order_by(User.full_name, User.id).all())
    teams = db.query(Department).order_by(Department.name, Department.id).all()
    return {"version": policy.version if policy else 0, "director_user_id": policy.director_user_id if policy else None,
            "departments": policy.departments if policy else [],
            "teams": [{"id": t.id, "name": t.name, "parent_id": t.parent_id,
                       "heads": [people[i] for i in t.head_user_ids or [] if i in people]} for t in teams],
            "people": [{"id": uid, "name": name} for uid, name in people.items()]}


@router.put("")
def save_policy(body: PolicyEdit, user=Depends(require_admin), db=Depends(get_db)):
    policy = db.get(TopupPolicy, 1)
    if body.version != (policy.version if policy else 0):
        raise HTTPException(409, "设置已被其他管理员修改，请重新读取")
    ids = [r.portal_id for r in body.departments]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "同一门户部门只能关联一次")
    if ids and db.query(Department).filter(Department.id.in_(ids)).count() != len(ids):
        raise HTTPException(422, "所选门户部门已不存在，请重新读取")
    if ids:
        director = db.get(User, body.director_user_id) if body.director_user_id else None
        if not director or not director.is_active:
            raise HTTPException(422, "请从在职员工中选择组长提交时的总经理审批人")
        mapped_uid(director)
    
    
    known = {r["native_id"]: r for r in policy.departments} if policy else {}
    bindings = []
    access = None
    for rule in body.departments:
        dep = known.get(rule.native_id)
        if dep is None:
            if rule.native_id == "0" or rule.native_id.startswith("od-"):
                raise HTTPException(422, "请选择有效的业务部门")
            access = access or fs.transport.token()
            data = fs.transport.call("GET", "/contact/v3/departments/" + quote(rule.native_id, safe=""), access,
                                     params={"department_id_type": "department_id"})
            dep = directory_department(data.get("data", {}).get("department", {}))
            if not dep or dep["native_id"] != rule.native_id:
                raise HTTPException(422, "飞书部门已变化，请重新选择")
            known[rule.native_id] = dep
        bindings.append({"portal_id": rule.portal_id, "native_id": dep["native_id"],
                         "open_id": dep["open_id"], "name": dep["name"]})
    if policy is None:
        policy = TopupPolicy(id=1)
        db.add(policy)
    policy.departments = bindings
    policy.director_user_id = body.director_user_id if ids else None
    policy.updated_by, policy.updated_at = user.id, now()
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "设置已被其他管理员修改，请重新读取") from None
    return read_policy(db)


def routes_for(db, user, *, lock=False):
    """None means pre-cutover legacy settings. A saved empty list disables all routes."""
    policy = db.get(TopupPolicy, 1, populate_existing=True, with_for_update={"read": True} if lock else None)
    if policy is None:
        return None
    rules = {r["portal_id"]: r for r in policy.departments}
    if not rules:
        return []
    teams = (db.query(Department).join(user_departments)
             .filter(user_departments.c.user_id == user.id, Department.id.in_(rules))
             .populate_existing().order_by(Department.id).all())
    
    is_head = bool(get_head_dept_ids(user, db))
    options = []
    for team in teams:
        rule = rules[team.id]
        heads = team.head_user_ids or []
        candidates = [policy.director_user_id] if is_head else heads
        if not candidates:
            continue
        people = (db.query(User.id, User.full_name).filter(User.id.in_(candidates),
                  User.is_active.is_(True), User.id != user.id).order_by(User.id).all())
        for uid, name in people:
            options.append({"key": f"d{team.id}u{uid}", "label": name, "portal_approver_id": uid,
                            "department_id": rule["native_id"], "open_department_id": rule["open_id"],
                            "department_name": rule["name"], "team_name": team.name})
    return options
