from datetime import datetime, timedelta
from hashlib import sha256
import json
import logging
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError

from ops_opening import notify
from ops_opening.access import roster
from ops_opening.models import OpeningPlan as Plan, OpeningPlanItem as Item, OpeningActiveDay as Active, OpeningPlanEvent as Event


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)


def items_for(db, plan_id):
    return db.query(Item).filter(Item.plan_id == plan_id).order_by(Item.employee_id, Item.work_date).all()


def progress_roster(db, access, week_start, *, employee_ids=None):
    ids = access.allowed_ids if employee_ids is None else access.allowed_ids.intersection(employee_ids)
    items = db.query(Item).join(Active, Active.item_id == Item.id).filter(
        Active.employee_id.in_(ids), Active.work_date >= week_start,
        Active.work_date <= week_start + timedelta(days=6)).order_by(Item.employee_id, Item.work_date).all()
    today = now().date()
    if week_start < today - timedelta(days=today.weekday()):
        
        people = {i.employee_id: {"id": i.employee_id, "name": i.employee_name, "team_name": i.team_name} for i in items}
    else:
        people = {p["id"]: p for p in roster(db, access, week_start=week_start) if p["id"] in ids}
    return people, items


def can_edit(plan, items, access):
    return access.can_manage and (access.admin or plan.owner_id == access.user_id) and all(i.employee_id in access.allowed_ids for i in items)


def get_plan(db, plan_id, access, *, write=False):
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(404, "计划不存在")
    items = items_for(db, plan_id)
    editable = can_edit(plan, items, access)
    if write and not editable:
        raise HTTPException(403, "没有修改该计划的权限或人员范围已变化")
    if not editable and (plan.state == "draft" or not any(i.employee_id in access.allowed_ids for i in items)):
        raise HTTPException(404, "计划不存在")
    return plan, items


def serialize(plan, items, access, db=None):
    own = [i for i in items if i.employee_id in access.allowed_ids]
    editable = can_edit(plan, items, access)
    out = {"id": plan.id, "week_start": plan.week_start.isoformat(), "title": plan.title,
           "state": plan.state, "version": plan.version, "previous_id": plan.previous_id,
           "reason": plan.reason if editable else "", "can_edit": editable,
           "created_at": plan.created_at.isoformat(), "published_at": plan.published_at.isoformat() if plan.published_at else None,
           "people_count": len({i.employee_id for i in own}), "total_target": sum(i.target_count or 0 for i in own),
           "items": [{"employee_id": i.employee_id, "employee_name": i.employee_name, "team_name": i.team_name,
                      "work_date": i.work_date.isoformat(), "target_count": i.target_count, "note": i.note} for i in own]}
    if db is not None and editable:
        
        out["notice"] = notify.summary(db, plan.id)
        out["events"] = [{"action": e.action, "actor_name": e.actor_name, "note": e.note, "created_at": e.created_at.isoformat()}
                         for e in db.query(Event).filter(Event.plan_id == plan.id).order_by(Event.id).all()]
    return out


def validate_items(db, payload, access):
    if not access.can_manage:
        raise HTTPException(403, "没有周计划发布权限")
    people = {p["id"]: p for p in roster(db, access, week_start=payload.week_start)}
    seen = set()
    for item in payload.items:
        if item.employee_id not in people:
            raise HTTPException(403, "包含非铺货开品人员、组长、未授权或已停用员工，请重新核对人员")
        if not payload.week_start <= item.work_date <= payload.week_start + timedelta(days=6):
            raise HTTPException(422, "任务日期必须在所选周内")
        key = (item.employee_id, item.work_date)
        if key in seen:
            raise HTTPException(422, "同一员工同一天不能重复安排")
        seen.add(key)
    return people


def write_items(db, plan, payload, people):
    for item in payload.items:
        person = people[item.employee_id]
        db.add(Item(plan_id=plan.id, employee_id=item.employee_id, employee_name=person["name"],
                    team_name=person["team_name"], work_date=item.work_date, target_count=item.target_count, note=item.note))


def event(db, plan, access, action, note=""):
    db.add(Event(plan_id=plan.id, actor_id=access.user_id, actor_name=access.user_name,
                 action=action, note=note, created_at=now()))


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "人员日期已有有效计划，或此版本已创建修订，请刷新核对") from None


def create_plan(db, payload, access):
    people = validate_items(db, payload, access)
    plan = Plan(week_start=payload.week_start, title=payload.title, owner_id=access.user_id,
                state="draft", version=1, reason="", created_at=now(), updated_at=now())
    db.add(plan)
    db.flush()
    write_items(db, plan, payload, people)
    event(db, plan, access, "created")
    commit(db)
    return serialize(plan, items_for(db, plan.id), access, db)


def save_plan(db, plan_id, payload, access):
    plan, _ = get_plan(db, plan_id, access, write=True)
    if plan.previous_id and payload.week_start != plan.week_start:
        raise HTTPException(422, "修订不能更换周次")
    people = validate_items(db, payload, access)
    result = db.execute(update(Plan).where(Plan.id == plan_id, Plan.state == "draft", Plan.version == payload.expected_version)
                        .values(title=payload.title, week_start=payload.week_start, version=Plan.version + 1, updated_at=now())
                        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "计划已变化或已发布，请刷新后再编辑")
    db.query(Item).filter(Item.plan_id == plan_id).delete(synchronize_session="fetch")
    write_items(db, plan, payload, people)
    event(db, plan, access, "draft_saved")
    commit(db)
    db.expire_all()
    return serialize(db.get(Plan, plan_id), items_for(db, plan_id), access, db)


def preview(db, plan_id, expected_version, access):
    plan, items = get_plan(db, plan_id, access, write=True)
    if plan.state != "draft" or plan.version != expected_version:
        raise HTTPException(409, "计划已变化，请重新预览")
    active_people = {p["id"] for p in roster(db, access, week_start=plan.week_start)}
    errors = []
    if not items or not any(i.target_count is not None for i in items):
        errors.append("至少需要一个明确的每日目标，0 也表示有效安排")
    if any(i.employee_id not in active_people for i in items):
        errors.append("计划包含非铺货开品人员、组长、已停用或不在权限范围的员工")
    conflicts = db.query(Active).filter(Active.employee_id.in_({i.employee_id for i in items}),
                                       Active.work_date >= plan.week_start, Active.work_date <= plan.week_start + timedelta(days=6)).all()
    keys = {(i.employee_id, i.work_date) for i in items}
    if any((a.employee_id, a.work_date) in keys and a.plan_id != plan.previous_id for a in conflicts):
        errors.append("存在同员工同日期的已发布目标，请从原计划发起修订")
    result = serialize(plan, items, access)
    result["day_totals"] = {str(plan.week_start + timedelta(days=d)): sum(i.target_count or 0 for i in items if i.work_date == plan.week_start + timedelta(days=d)) for d in range(7)}
    result["errors"] = errors
    result["preview_token"] = sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return result


def publish(db, plan_id, payload, access):
    plan, items = get_plan(db, plan_id, access, write=True)
    if plan.state == "published" and plan.version == payload.expected_version + 1:
        return serialize(plan, items, access, db)
    reviewed = preview(db, plan_id, payload.expected_version, access)
    if reviewed["preview_token"] != payload.preview_token:
        raise HTTPException(409, "预览内容已变化，请重新预览")
    if reviewed["errors"]:
        raise HTTPException(422, "；".join(reviewed["errors"]))
    claimed = db.execute(update(Plan).where(Plan.id == plan_id, Plan.state == "draft", Plan.version == payload.expected_version)
                         .values(state="published", version=Plan.version + 1, published_at=now(), updated_at=now())
                         .execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "计划已变化，请刷新")
    if plan.previous_id:
        old, old_items = get_plan(db, plan.previous_id, access, write=True)
        changed = db.execute(update(Plan).where(Plan.id == old.id, Plan.state == "published")
                             .values(state="superseded", updated_at=now()).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "原计划已被其他版本取代")
        db.query(Active).filter(Active.plan_id == old.id).delete(synchronize_session=False)
        event(db, old, access, "superseded", f"被计划 #{plan_id} 取代：{plan.reason}")
    for item in items:
        db.add(Active(employee_id=item.employee_id, work_date=item.work_date, plan_id=plan_id, item_id=item.id))
    event(db, plan, access, "published", plan.reason)
    
    
    notify.prepare(db, plan, items, now())
    commit(db)
    db.expire_all()
    return serialize(db.get(Plan, plan_id), items_for(db, plan_id), access, db)


def deliver_notices(db, plan_id, access):
    """See the collaboration README for environment and data scope."""
    plan, items = get_plan(db, plan_id, access, write=True)
    if plan.state != "published":
        return None
    return notify.deliver(db, plan, items)


def deliver_notices_background(plan_id, user_id):
    """响应后投递一批；只传 ID，不能复用请求 Session 或跨线程 ORM 对象。"""
    import database
    from auth.models import User
    from ops_opening.access import get_access

    try:
        with database.SessionLocal() as db:
            user = db.get(User, user_id)
            if user is None or not user.is_active:
                return
            deliver_notices(db, plan_id, get_access(user, db))
    except Exception as exc:  
        logging.getLogger(__name__).warning(
            "ops_opening.notice_background_failed plan=%s user=%s error_type=%s",
            plan_id, user_id, type(exc).__name__,
        )


def revise(db, plan_id, payload, access):
    plan, items = get_plan(db, plan_id, access, write=True)
    if plan.state != "published" or plan.version != payload.expected_version:
        raise HTTPException(409, "只能修订当前已发布版本")
    existing = db.query(Plan).filter(Plan.previous_id == plan_id).first()
    if existing:
        return serialize(*get_plan(db, existing.id, access, write=True), access, db)
    revision = Plan(week_start=plan.week_start, title=plan.title, owner_id=access.user_id,
                    state="draft", version=1, previous_id=plan.id, reason=payload.reason,
                    created_at=now(), updated_at=now())
    db.add(revision)
    try:
        db.flush()
        for i in items:
            db.add(Item(plan_id=revision.id, employee_id=i.employee_id, employee_name=i.employee_name,
                        team_name=i.team_name, work_date=i.work_date, target_count=i.target_count, note=i.note))
        event(db, revision, access, "revision_created", payload.reason)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "已有其他人创建修订，请刷新") from None
    return serialize(revision, items_for(db, revision.id), access, db)


def list_plans(db, access, week_start, page, page_size):
    allowed_item = exists(select(Item.id).where(Item.plan_id == Plan.id, Item.employee_id.in_(access.allowed_ids)))
    query = db.query(Plan).filter(allowed_item)
    if not access.admin:
        outside = exists(select(Item.id).where(Item.plan_id == Plan.id, Item.employee_id.notin_(access.allowed_ids)))
        draft_allowed = (Plan.owner_id == access.user_id) & ~outside if access.can_manage else False
        query = query.filter((Plan.state != "draft") | draft_allowed)
    if week_start:
        query = query.filter(Plan.week_start == week_start)
    total = query.count()
    rows = query.order_by(Plan.week_start.desc(), Plan.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"items": [serialize(p, items_for(db, p.id), access) for p in rows], "total": total, "page": page, "page_size": page_size}
