"""任务当前处理人由状态和角色推导；统一待办只投影流程，不能独立勾选完成。"""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import case, and_, func

from auth.models import User
from auth.utils import is_admin
from digital_work.models import Demand, Entry


def intake_user_id(db):
    from config import config
    uid = config.get("digital_work", {}).get("coordinator_user_id")
    person = db.query(User).filter(User.id == uid, User.is_active.is_(True)).first() if uid else None
    if person is None:
        raise HTTPException(503, "受理负责人尚未配置，请联系管理员")
    from portal.router import get_user_visible_menu_keys
    if not is_admin(person) and "digital_work" not in get_user_visible_menu_keys(person, db):
        raise HTTPException(503, "受理负责人尚无工作台权限，请联系管理员")
    return person.id


def coordinates(row, user):
    return is_admin(user) or row.coordinator_id == user.id


def handler_expression():
    return case(
        (Demand.status.in_(["done", "cancelled"]), None),
        (Demand.status == "submitted", Demand.coordinator_id),
        (and_(Demand.status == "returned", Demand.return_target == "requester"),
         case((Demand.requester_id.is_(None), Demand.coordinator_id), else_=Demand.requester_id)),
        (and_(Demand.status == "acceptance", Demand.requester_id.isnot(None), Demand.owner_id.isnot(None), func.trim(Demand.acceptance) != ""), Demand.requester_id),
        (Demand.status == "acceptance", Demand.coordinator_id),
        (Demand.owner_id.is_(None), Demand.coordinator_id),
        else_=Demand.owner_id,
    )


def task_state(row):
    if row.status in {"done", "cancelled"}:
        return None, "已归档", "查看记录"
    if row.status == "submitted":
        return row.coordinator_id, "待受理分配", "受理并分配开发人"
    if row.status == "returned" and row.return_target == "requester":
        return row.requester_id or row.coordinator_id, "待补充需求", "补充资料并重新提交"
    if row.status == "acceptance":
        if not row.requester_id or not row.owner_id or not row.acceptance.strip():
            return row.coordinator_id, "待完善交接", "补齐责任人与验收标准"
        return row.requester_id, "待需求人反馈", "实测并反馈通过或返工"
    if not row.owner_id:
        return row.coordinator_id, "待分配", "分配开发人"
    if row.status == "planned":
        return row.owner_id, "待开始开发", "确认计划并开始开发"
    if row.status == "returned":
        return row.owner_id, "待返工", "按反馈修改并再次交付"
    return row.owner_id, "开发中", "记录对接和工时，完成后提交反馈"


def actions(row, user):
    if row.status in {"done", "cancelled"}:
        return []
    result = ["cancelled"] if coordinates(row, user) else []
    if row.status == "submitted" and coordinates(row, user):
        result.append("returned")
    if row.status == "returned" and row.return_target == "requester" and row.requester_id == user.id:
        result.append("submitted")
    if row.owner_id == user.id:
        if row.status in {"planned", "developing"} or (row.status == "returned" and row.return_target == "developer"):
            result.append("submitted")
        if row.status == "planned" or (row.status == "returned" and row.return_target == "developer"):
            result.append("developing")
        if row.status == "developing":
            result.append("acceptance")
    return result


def describe(row, user, names):
    uid, stage, action = task_state(row)
    return {"coordinator_name": names.get(row.coordinator_id, "未配置"), "current_handler_id": uid,
            "current_handler_name": names.get(uid, "无人待处理" if uid is None else "待核实账号"),
            "task_stage": stage, "task_action": action, "is_my_task": uid == user.id,
            "can_assign": coordinates(row, user) and row.status not in {"done", "cancelled"} and not (row.status == "returned" and row.return_target == "requester"),
            "next_statuses": actions(row, user), "can_transition": bool(actions(row, user))}


def record(row, before, action, note, user, db):
    after = task_state(row)
    ids = {uid for uid in (before[0], after[0]) if uid is not None}
    names = dict(db.query(User.id, User.full_name).filter(User.id.in_(ids)).all()) if ids else {}
    db.add(Entry(demand_id=row.id, kind="audit", author_id=user.id, author_name=user.full_name,
                 content=f"{action}：{note}", created_at=datetime.now(),
                 flow_snapshot={"action": action, "owner_id": row.owner_id, "from_stage": before[1], "to_stage": after[1],
                                "from_handler": names.get(before[0], "—"), "to_handler": names.get(after[0], "—"),
                                "from_handler_id": before[0], "to_handler_id": after[0]}))
