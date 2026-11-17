import os

from fastapi import Depends, HTTPException
from sqlalchemy import and_, func, inspect, or_
from auth.models import Department, User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu
from supply_chain.models import TABLES, Task, RegistrationJob, ImportBatch

_menu_access = require_any_menu("supply_chain", "listing")


def access(user=Depends(_menu_access), db=Depends(get_db)):
    
    existing = set(inspect(db.connection()).get_table_names())
    if any(table.name not in existing for table in TABLES):
        raise HTTPException(503, {
            "code": "supply_chain_schema_pending",
            "message": "供应链数据库尚未更新，请联系管理员执行部署迁移（含088、098）后刷新",
        })
    columns = {c["name"] for c in inspect(db.connection()).get_columns(Task.__tablename__)}
    if "workflow_version" not in columns:
        raise HTTPException(503, {"code": "supply_chain_schema_pending", "message": "供应链数据库尚未更新，请执行098号部署迁移后刷新"})
    job_columns = {c["name"] for c in inspect(db.connection()).get_columns(RegistrationJob.__tablename__)}
    if not {"progress", "attempts", "run_token", "lease_until", "next_attempt_at"} <= job_columns:
        raise HTTPException(503, {"code": "supply_chain_schema_pending", "message": "供应链自动录入数据库尚未更新，请执行099号部署迁移后刷新"})
    archive_columns = {c["name"] for c in inspect(db.connection()).get_columns(ImportBatch.__tablename__)}
    if not {"archive", "archive_status"} <= archive_columns:
        raise HTTPException(503, {"code": "supply_chain_schema_pending", "message": "供应链共享盘归档尚未更新，请执行100号部署迁移后刷新"})
    return user


def coordinator_id():
    return int(os.environ.get("SUPPLY_CHAIN_COORDINATOR_USER_ID", "71"))


def department_id():
    return int(os.environ.get("SUPPLY_CHAIN_DEPARTMENT_ID", "34"))


def menus(user, db):
    from portal.router import get_user_visible_menu_keys
    return {"listing", "supply_chain"} if is_admin(user) else get_user_visible_menu_keys(user, db)


def manager(user, db):
    return is_admin(user) or (user.id == coordinator_id() and user.is_active and "supply_chain" in menus(user, db) and any(d.id == department_id() for d in user.departments))


def importer(user, db):
    return "listing" in menus(user, db)


def sourcing(user, db):
    return "supply_chain" in menus(user, db) and user.is_active and any(d.id == department_id() for d in user.departments)


def staff(db):
    return db.query(User).filter(User.is_active.is_(True), User.departments.any(Department.id == department_id())).order_by(User.full_name).all()


def preview_user(uid, user, db):
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可查看员工工作台")
    target = db.get(User, uid)
    if target is None or not target.is_active or not any(d.id == department_id() for d in target.departments):
        raise HTTPException(404, "供应链员工不存在或已不在职")
    return target


def require_manager(user, db):
    if not manager(user, db):
        raise HTTPException(403, "仅供应链主管或管理员可执行")


def require_importer(user, db):
    if not importer(user, db):
        raise HTTPException(403, "仅运营可提交开发需求")


def valid_coordinator(db):
    u = db.get(User, coordinator_id())
    if u is None or not u.is_active or not manager(u, db):
        raise HTTPException(422, "供应链主管未配置完成，请核对在职状态、部门和菜单权限")
    return u


def valid_assignee(uid, db):
    u = db.get(User, uid)
    if u is None or not sourcing(u, db):
        raise HTTPException(422, "只能分配给有供应链权限的本部门在职员工")
    return u


def reviewer_id(t):
    return (t.source_data or {}).get("_reviewer_id", t.requester_id) if t.workflow_version == 2 else None


def reviewer_filter(uid):
    return and_(Task.workflow_version == 2,
                func.coalesce(Task.source_data["_reviewer_id"].as_integer(), Task.requester_id) == uid)


def query(user, db):
    q = db.query(Task)
    if manager(user, db):
        return q
    conditions = []
    if importer(user, db):
        conditions.append(Task.requester_id == user.id)
        conditions.append(reviewer_filter(user.id))
    if sourcing(user, db):
        conditions.append(Task.assignee_id == user.id)
    return q.filter(or_(*conditions)) if conditions else q.filter(False)


def task_or_404(task_id, user, db, lock=False):
    q = query(user, db).filter(Task.id == task_id)
    t = (q.with_for_update() if lock else q).first()
    if t is None:
        raise HTTPException(404, "任务不存在或无权访问")
    return t


def can_source(t, user, db):
    return t.workflow_version != 3 and t.assignee_id == user.id and sourcing(user, db) and t.status in {"assigned", "sourcing", "returned"}


def require_source(t, user, db):
    if not can_source(t, user, db):
        raise HTTPException(403, "只能处理分配给自己的待寻源任务")


def can_edit_cancelled_product(t, user, db):
    return (t.status == "cancelled" and t.workflow_version in {1, 2}
            and user.is_active and manager(user, db))


def can_cancel(t, user, db):
    return (user.is_active and t.status not in {"approved", "rejected", "failed", "cancelled"}
            and (manager(user, db) or can_source(t, user, db)))


def can_edit_assets(t, user, db):
    
    return t.requester_id == user.id and importer(user, db) and t.status in {"pending_assignment", "needs_info"}


def requirements_owner(t, user, db):
    return (t.requester_id == user.id and importer(user, db)
            and (t.workflow_version == 1 or user.is_active))


def requirements_edit_block_reason(t, user, db, job=None):
    if not requirements_owner(t, user, db):
        return "仅原需求运营可修改需求资料"
    states = {"pending_assignment", "needs_info"}
    if t.workflow_version in {2, 3}:
        states |= {"assigned", "sourcing", "returned", "pending_review"}
        if t.status == "approved":
            if t.workflow_version == 2 and t.assignee_id == user.id:
                return "需求运营不能同时承担本人任务的采购寻源和终审，请先核对任务"
            from supply_chain.registration_correction import blocked_reason
            return blocked_reason(t, job, requirements_only=True)
    return "" if t.status in states else "当前任务已结束，不能修改需求资料"


def can_edit_requirements(t, user, db, job=None):
    return not requirements_edit_block_reason(t, user, db, job)


def can_withdraw_requirements(t, user, db):
    return (t.workflow_version == 2 and user.is_active and t.requester_id == user.id
            and t.assignee_id != user.id and importer(user, db)
            and t.status in {"assigned", "sourcing", "returned", "pending_review"})


def can_withdraw_submission(t, user, db):
    return (t.workflow_version == 2 and t.assignee_id == user.id
            and t.requester_id != user.id and sourcing(user, db)
            and t.status == "pending_review")


def can_review(t, user, db):
    if t.workflow_version == 3:
        return False
    if t.workflow_version == 2:
        return user.is_active and importer(user, db) and reviewer_id(t) == user.id and t.assignee_id != user.id
    return manager(user, db)


def require_reviewer(t, user, db):
    if not can_review(t, user, db):
        raise HTTPException(403, "新流程仅当前审核运营可审核，且不能自审本人寻源；历史任务由主管审核")
