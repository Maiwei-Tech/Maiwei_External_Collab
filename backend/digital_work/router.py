"""See the collaboration README for environment and data scope."""
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from fastapi.responses import Response
from pydantic import ValidationError
from urllib.parse import quote
from sqlalchemy import or_, and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from auth.models import User, Department
from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from database import get_db
from digital_work.models import Attachment, Demand, DevelopmentMember, DemandSource, Entry, Review, ReviewRevision, HistoricalReview
from digital_work.historical_reviews import historical_fields
from digital_work.attachments import attachment_data, delivery_attachment_ids, read_files, save_files
from digital_work.schemas import DemandInput, DemandUpdate, EntryInput, ReviewCreate, ReviewUpdate, Transition, CompleteDevelopment, AssignInput, FollowUp, MemberTaskAction, FeedbackTransfer, CapacityPlanInput, TimeBackfillInput, RequesterChange, DeliveryUpdate
from digital_work import flow, todo_bridge, delivery as delivery_records
from digital_work.ai_review.router import router as ai_scenarios_router
from digital_work.access import access, workspace_access, workspace_allowed, request_tool_allowed, entry_allowed, DIGITAL_DEPARTMENTS
from scope import _get_user_head_dept_ids, _resolve_target_user_ids

router = APIRouter(prefix="/api/digital-work", tags=["数字化工作台"])
router.include_router(ai_scenarios_router)


@router.get('/notification-health')
def notification_health(user=Depends(workspace_access)):
    """在当前 Web 进程内只读核验雅典娜，不发送测试消息。"""
    if not is_admin(user):
        raise HTTPException(403, '仅管理员可检查通知配置')
    from digital_work.check_notifications import check
    return check()

FIELD_LABELS = {"title": "需求名称", "description": "业务说明", "requester_id": "需求负责人", "owner_id": "开发人ID", "priority": "优先级", "cycle": "任务周期", "cycle_note": "周期说明", "frequency": "任务频次", "baseline_hours": "原流程耗时", "estimated_hours": "预计开发工时", "due_date": "计划完成日期", "acceptance": "验收标准", "sop_url": "SOP链接", "recording_url": "录屏链接", "progress": "开发进度"}


def name(user):
    return user.full_name or user.username


def manager(user, db):
    return is_admin(user) or bool(_get_user_head_dept_ids(user, db))


def team(user, db):
    return None if is_admin(user) else _resolve_target_user_ids(user, db)


def scoped_demands(user, db):
    q = db.query(Demand)
    ids = team(user, db)
    if ids is not None:
        q = q.filter(or_(Demand.requester_id.in_(ids), Demand.owner_id.in_(ids), Demand.developers.any(DevelopmentMember.user_id.in_(ids)), Demand.created_by == user.id, Demand.coordinator_id == user.id))
    return q


def demand_or_404(demand_id, user, db, lock=False):
    q = scoped_demands(user, db).filter(Demand.id == demand_id)
    row = (q.with_for_update() if lock else q).first()
    if row is None:
        raise HTTPException(404, "需求不存在或无权访问")
    return row


def check_version(row, version):
    if row.version != version:
        raise HTTPException(409, "记录已被更新，请刷新后重新操作")


def active_user(uid, db):
    user = db.query(User).filter(User.id == uid, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(422, "所选人员不存在或已停用")
    return user


def digital_developers(db):
    return db.query(User).filter(
        User.is_active.is_(True),
        User.departments.any(Department.name.in_(DIGITAL_DEPARTMENTS)),
    )


def workspace_developer(user, db):
    return (
        digital_developers(db).filter(User.id == user.id).first() is not None
        or db.query(Demand.id).filter(Demand.owner_id == user.id).first() is not None
    )


def active_developer(uid, db):
    developer = digital_developers(db).filter(User.id == uid).first()
    if developer is None:
        raise HTTPException(422, "开发人仅可选择数字化部门在职人员")
    return developer


def can_edit(row, user, db):
    return flow.coordinates(row, user) or row.owner_id == user.id or (row.requester_id == user.id and row.status in {"submitted", "returned"})


def check_people(payload, user, db):
    requester_id = payload.requester_id or user.id
    active_user(requester_id, db)
    if payload.owner_id:
        active_developer(payload.owner_id, db)
    if requester_id != user.id and not manager(user, db):
        raise HTTPException(403, "仅主管可代建需求")
    if payload.owner_id not in (None, user.id) and not manager(user, db):
        raise HTTPException(403, "请由主管分配开发人，或自行认领")
    ids = team(user, db)
    if ids is not None and manager(user, db):
        if requester_id != user.id and requester_id not in ids:
            raise HTTPException(403, "只能代本部门范围内人员提交")
        if payload.owner_id and payload.owner_id not in ids:
            raise HTTPException(403, "开发人不在可管理范围内")
    return requester_id


def audit(row, content, user, db):
    db.add(Entry(demand_id=row.id, kind="audit", content=content, author_id=user.id, author_name=name(user)))


def touch(row):
    row.version += 1
    row.updated_at = datetime.now()


def save_demand(row, user, db, messages=None, *, silent=False):
    notification = todo_bridge.commit(row, user, db, messages, silent=silent)
    result = demand_data(row, user, db)
    if notification:
        result['notification'] = notification
    return result


def plain(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def is_developer_member(row, uid):
    return row.owner_id == uid or any(member.user_id == uid for member in row.developers)


def member_task_stage(row):
    return row.owner_id is not None and (row.status in {"planned", "developing"} or (row.status == "returned" and row.return_target == "developer"))


def my_pending_expression(uid):
    return or_(flow.handler_expression() == uid,
               and_(Demand.owner_id != uid,
                    or_(Demand.status.in_(["planned", "developing"]),
                        and_(Demand.status == "returned", Demand.return_target == "developer")),
                    Demand.developers.any(and_(DevelopmentMember.user_id == uid, DevelopmentMember.completed_at.is_(None)))))


def development_data(row, names):
    members = [{"user_id": m.user_id, "name": names.get(m.user_id) or "已离职人员",
                "responsibility": m.responsibility, "completed_at": m.completed_at, "completion_note": m.completion_note} for m in row.developers]
    if not members and row.owner_id:
        members = [{"user_id": row.owner_id, "name": names.get(row.owner_id) or "已离职人员", "responsibility": ""}]
    return {"development_mode": "multiple" if len(members) > 1 else "single", "developers": members}


def demand_data(row, user, db, names=None):
    names = names if names is not None else dict(db.query(User.id, User.full_name).all())
    data = plain(row)
    data.update(development_data(row, names))
    data["can_log_time"] = is_developer_member(row, user.id)
    data.update(requester_name=names.get(row.requester_id, "待主管确认"), owner_name=names.get(row.owner_id, "待分配"),
                can_edit=can_edit(row, user, db) and row.status not in {"done", "cancelled"},
                can_feedback=row.requester_id == user.id,
                can_change_requester=flow.coordinates(row, user))
    data.update(flow.describe(row, user, names))
    data["can_transfer_feedback"] = row.status == "acceptance" and (row.requester_id == user.id or flow.coordinates(row, user))
    data["can_close_own_request"] = (
        row.status == "developing" and row.requester_id == row.owner_id == user.id
    )
    data["can_submit_delivery"] = row.status == "acceptance" and row.owner_id == user.id
    own_member = next((m for m in row.developers if m.user_id == user.id and m.user_id != row.owner_id), None)
    data["can_complete_member_task"] = bool(own_member and not own_member.completed_at and member_task_stage(row))
    data["can_reopen_member_task"] = member_task_stage(row) and (row.owner_id == user.id or flow.coordinates(row, user))
    if data["can_complete_member_task"]:
        data.update(is_my_task=True, personal_task_stage="待完成分工", personal_task_action=own_member.responsibility)
    return data



CYCLE_VIEWER_USER_ID = 79


def can_view_cycles(user):
    return user.id == CYCLE_VIEWER_USER_ID


def can_view_roi(user, db):
    """部门损益表只给管理员和受理负责人，不随部门主管范围放开。"""
    return is_admin(user) or user.id == flow.intake_user_id(db)


@router.get("/meta")
def metadata(user=Depends(access), db: Session = Depends(get_db)):
    ids = team(user, db)
    users = db.query(User).filter(User.is_active.is_(True)).order_by(User.full_name).all()
    coordinator = flow.intake_user_id(db)
    is_developer = workspace_developer(user, db)
    return {"user_id": user.id, "is_admin": is_admin(user), "can_manage": manager(user, db) or user.id == coordinator,
            "can_view_cycles": can_view_cycles(user),
            "can_view_roi": can_view_roi(user, db),
            "can_access_workspace": workspace_allowed(user, db),
            "workspace_role": "manager" if is_admin(user) or user.id == coordinator else "developer" if is_developer else "requester",
            "coordinator_id": coordinator, "coordinator_name": next((name(u) for u in users if u.id == coordinator), "未配置"),
            "people": [{"id": u.id, "name": name(u)} for u in users],
            "developers": [{"id": u.id, "name": name(u)} for u in digital_developers(db).order_by(User.full_name).all()],
            "managed_ids": [u.id for u in users if ids is None or user.id == coordinator or u.id in ids]}


@router.get("/my-tasks")
def my_tasks(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), unlinked_only: bool = False,
             user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if not workspace_allowed(user, db) and not request_tool_allowed(user, db):
        return {"available": False, "total": 0, "items": []}
    query = scoped_demands(user, db).filter(my_pending_expression(user.id))
    if unlinked_only:
        from todo.models import Todo, TodoDispatch
        linked = db.query(TodoDispatch.external_id).join(Todo).filter(
            TodoDispatch.source_key == todo_bridge.SOURCE, Todo.user_id == user.id,
            Todo.status == 'pending').all()
        query = query.filter(Demand.id.notin_([int(key.split(':')[1]) for (key,) in linked]))
    total = query.count()
    names = dict(db.query(User.id, User.full_name).all())
    rows = query.order_by(Demand.updated_at.desc(), Demand.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"available": True, "total": total, "items": [demand_data(r, user, db, names) for r in rows]}


@router.get("/demands")
def demands(q: str = Query("", max_length=200), status: str = Query("", max_length=24),
            mine: bool = False, unassigned: bool = False, inbox: bool = False, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
            user=Depends(access), db: Session = Depends(get_db)):
    query = scoped_demands(user, db)
    if q.strip():
        query = query.filter(Demand.title.contains(q.strip(), autoescape=True))
    if status:
        query = query.filter(Demand.status == status)
    if mine:
        query = query.filter(or_(Demand.owner_id == user.id, Demand.developers.any(user_id=user.id), Demand.requester_id == user.id))
    if unassigned:
        query = query.filter(or_(Demand.owner_id.is_(None), Demand.requester_id.is_(None)))
    if inbox:
        query = query.filter(my_pending_expression(user.id))
    total = query.count()
    names = dict(db.query(User.id, User.full_name).all())
    
    order = (Demand.updated_at.desc(), Demand.id.desc()) if inbox else (Demand.created_at.desc(), Demand.id.desc())
    rows = query.order_by(*order).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "items": [demand_data(r, user, db, names) for r in rows]}


def build_demand(payload, user, db):
    data = payload.model_dump(exclude={"baseline_unknown"})
    data["requester_id"] = check_people(payload, user, db)
    if payload.owner_id and not is_admin(user):
        raise HTTPException(422, "需求先提交给受理负责人，由负责人分配开发人")
    row = Demand(**data, created_by=user.id, coordinator_id=flow.intake_user_id(db), status="submitted", return_target="requester")
    db.add(row)
    db.flush()
    flow.record(row, (None, "待提交", ""), "运营提交", "需求进入受理负责人的待分配", user, db)
    return row


@router.post("/demands")
def create_demand(payload: DemandInput, user=Depends(access), db: Session = Depends(get_db)):
    row = build_demand(payload, user, db)
    return save_demand(row, user, db)


@router.post("/demands/submit")
async def submit_with_files(payload: str = Form(...), files: list[UploadFile] = File(default=[]),
                            user=Depends(access), db: Session = Depends(get_db)):
    try:
        data = DemandInput.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "需求信息格式不正确，请核对必填内容")
    validated = await read_files(files)
    row = build_demand(data, user, db)
    saved = save_files(db, row.id, user.id, validated)
    if saved:
        audit(row, "提交需求附件：" + "、".join(a["filename"] for a in saved), user, db)
    
    result = await run_in_threadpool(save_demand, row, user, db)
    return {**result, "attachments": saved}


@router.post("/demands/{demand_id}/attachments")
async def add_attachments(demand_id: int, files: list[UploadFile] = File(...),
                          user=Depends(access), db: Session = Depends(get_db)):
    validated = await read_files(files)
    row = demand_or_404(demand_id, user, db, lock=True)
    if row.status in {"done", "cancelled"} or not (flow.coordinates(row, user) or user.id in {row.requester_id, row.owner_id, row.created_by} or is_developer_member(row, user.id)):
        raise HTTPException(403, "仅需求参与人可为未归档需求补充附件")
    saved = save_files(db, row.id, user.id, validated)
    audit(row, "补充需求附件：" + "、".join(a["filename"] for a in saved), user, db)
    touch(row)
    todo_bridge.sync(row, db, silent=True)
    db.commit()
    return saved


@router.get("/demands/{demand_id}/attachments/{attachment_id}")
def download_attachment(demand_id: int, attachment_id: int, user=Depends(access), db: Session = Depends(get_db)):
    demand_or_404(demand_id, user, db)
    item = db.query(Attachment).filter(Attachment.id == attachment_id, Attachment.demand_id == demand_id).first()
    if not item:
        raise HTTPException(404, "附件不存在")
    return Response(content=item.content, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(item.filename, safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/demands/{demand_id}/delivery/screenshots")
async def upload_delivery_screenshots(demand_id: int, files: list[UploadFile] = File(...),
                                     user=Depends(access), db: Session = Depends(get_db)):
    validated = await read_files(files, delivery_screenshots=True)
    metadata = await run_in_threadpool(delivery_records.upload_metadata, validated)
    row = demand_or_404(demand_id, user, db, lock=True)
    if row.owner_id != user.id or not (member_task_stage(row) or row.status == "acceptance"):
        raise HTTPException(403, "仅主开发人可为开发或待验收需求上传交付截图")
    saved = save_files(db, row.id, user.id, validated, delivery_screenshots=True)
    db.add(Entry(demand_id=row.id, kind="delivery_upload", author_id=user.id, author_name=name(user),
                 content=json.dumps({"attachment_ids": [item["id"] for item in saved]})))
    touch(row)
    todo_bridge.sync(row, db, silent=True)
    db.commit()
    return [{**item, **image, "purpose": "delivery"} for item, image in zip(saved, metadata)]


@router.get("/demands/{demand_id}")
def detail(demand_id: int, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db)
    result = demand_data(row, user, db)
    delivery_ids = delivery_attachment_ids(db, row.id)
    result["attachments"] = [{**attachment_data(a), **({"purpose": "delivery"} if a.id in delivery_ids else {})}
                             for a in db.query(Attachment).filter(Attachment.demand_id == row.id).order_by(Attachment.id).all()]
    result["total_minutes"] = db.query(func.coalesce(func.sum(Entry.minutes), 0)).filter(Entry.demand_id == row.id, Entry.kind == "time").scalar()
    result["flow_history"] = [plain(e) for e in db.query(Entry).filter(Entry.demand_id == row.id, Entry.flow_snapshot.isnot(None)).order_by(Entry.id).all()]
    from digital_work.cycle_times import calculate
    from types import SimpleNamespace
    if can_view_cycles(user):
        result["cycle_times"] = calculate(row, [SimpleNamespace(**event) for event in result["flow_history"]])
    result["testing_started_at"] = testing_time(row, db)
    result.update(delivery_records.details(row, db))
    source = db.query(DemandSource).filter(DemandSource.demand_id == row.id).first()
    if source:
        snapshot = source.snapshot
        result["source"] = {"code": source.source_code, "imported_at": source.imported_at,
                            "warnings": source.warnings,
                            "fields": {k: ("、".join(str(v.get("name", "")) if isinstance(v, dict) else str(v) for v in value) if isinstance(value, list) else value)
                                       for k, value in snapshot.items()}}
    return result


@router.put("/demands/{demand_id}")
def update_demand(demand_id: int, payload: DemandUpdate, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if not can_edit(row, user, db) or row.status in {"done", "cancelled"}:
        raise HTTPException(403, "当前需求不可编辑")
    if payload.requester_id != row.requester_id:
        if row.requester_id is not None or not payload.requester_id or not flow.coordinates(row, user):
            raise HTTPException(422, "仅主管可补全历史需求的负责人；已有负责人不可替换")
        active_user(payload.requester_id, db)
    if payload.owner_id != row.owner_id:
        if not flow.coordinates(row, user):
            raise HTTPException(403, "仅受理负责人可分配开发人")
        raise HTTPException(422, "请使用「分配任务」完成开发人交接，保留分配节点")
    if payload.due_date != row.due_date or payload.estimated_hours != row.estimated_hours:
        raise HTTPException(422, "请由受理负责人使用「分配任务 / 调整分工」调整排期和预计工时，并记录交接说明")
    if row.status in {"developing", "acceptance"} and payload.owner_id is None:
        raise HTTPException(422, "开发或验收中的需求必须保留开发人")
    changes = []
    before = flow.task_state(row)
    for key, value in payload.model_dump(exclude={"version", "baseline_unknown"}).items():
        old = getattr(row, key)
        if old != value:
            changes.append(f"{FIELD_LABELS[key]}: {old if old is not None else '未设置'} → {value if value is not None else '未设置'}")
            setattr(row, key, value)
    if changes:
        audit(row, "更新需求\n" + "\n".join(changes), user, db)
        if before[:2] != flow.task_state(row)[:2]:
            flow.record(row, before, "交接资料补全", "当前处理人随交接资料更新", user, db)
        touch(row)
    return save_demand(row, user, db, silent=before[:2] == flow.task_state(row)[:2])


@router.post("/demands/{demand_id}/requester")
def change_requester(demand_id: int, payload: RequesterChange,
                     user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if not flow.coordinates(row, user):
        raise HTTPException(403, "仅受理负责人或管理员可更正需求负责人")
    requester = active_user(payload.requester_id, db)
    if row.requester_id == requester.id:
        raise HTTPException(422, "请选择其他需求负责人")
    previous = db.get(User, row.requester_id) if row.requester_id else None
    before = flow.task_state(row)
    row.requester_id = requester.id
    note = (f"需求负责人：{name(previous) if previous else '待确认'} → {name(requester)}"
            f"\n更正说明：{payload.note or '修正需求归属'}")
    if before[:2] != flow.task_state(row)[:2]:
        flow.record(row, before, "更正需求负责人", note, user, db)
    else:
        audit(row, "更正需求负责人\n" + note, user, db)
    touch(row)
    return save_demand(row, user, db, silent=before[:2] == flow.task_state(row)[:2])


@router.post("/demands/{demand_id}/assign")
def assign(demand_id: int, payload: AssignInput, user=Depends(workspace_access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if not flow.coordinates(row, user):
        raise HTTPException(403, "仅该需求的受理负责人或管理员可分配")
    if row.status in {"done", "cancelled"}:
        raise HTTPException(422, "已归档任务不可分配")
    if row.status == "returned" and row.return_target == "requester":
        raise HTTPException(422, "请等待运营补充资料并重新提交后再分配")
    if payload.schedules:
        ends = [p.end_date for p in payload.schedules if p.end_date]
        if ends and payload.due_date and payload.due_date < max(ends):
            raise HTTPException(422, "整体完成日不能早于任何参与人的计划交付日")
        if ends and not payload.due_date and len(ends) == len(payload.schedules):
            payload.due_date = max(ends)
    previous_members = {m.user_id: m for m in row.developers}
    if payload.development_mode is None:
        if len(previous_members) > 1 and payload.owner_id != row.owner_id:
            raise HTTPException(422, "多人开发请刷新页面后明确选择分工，不能覆盖已有协作人员")
        members = ({uid: m.responsibility for uid, m in previous_members.items()}
                   if payload.owner_id == row.owner_id else {})
        members = members or {payload.owner_id: ""}
    else:
        members = {m.user_id: m.responsibility for m in (payload.developers or [])} or {payload.owner_id: ""}
    from portal.router import get_user_visible_menu_keys
    people = {}
    for uid in members:
        person = active_developer(uid, db)
        if not is_admin(person) and "digital_work" not in get_user_visible_menu_keys(person, db):
            raise HTTPException(422, f"{name(person)}尚无数字化工作台权限，请先授权")
        people[uid] = person
    developer = people[payload.owner_id]
    previous_split = {m.user_id: m.responsibility for m in row.developers} or ({row.owner_id: ""} if row.owner_id else {})
    split_changed = previous_split != members
    if payload.due_date and payload.due_date < date.today():
        raise HTTPException(422, "计划完成日期不能早于今天")
    before = flow.task_state(row)
    previous_owner = db.get(User, row.owner_id) if row.owner_id else None
    restart_handoff = row.status == "acceptance" and (
        row.owner_id != developer.id or not row.requester_id or not row.acceptance.strip()
    )
    notify = row.status == "submitted" or row.owner_id != developer.id or row.assigned_at is None or split_changed
    handoff = (f"{payload.note or '负责人调整分工'}\n开发人：{name(previous_owner) if previous_owner else '未分配'} → {name(developer)}"
               f"\n计划完成日期：{row.due_date or '未排期'} → {payload.due_date or '未排期'}"
               f"\n预计开发工时：{row.estimated_hours} → {payload.estimated_hours} 小时")
    if split_changed:
        old_names = {u.id: name(u) for u in db.query(User).filter(User.id.in_(previous_split)).all()}
        handoff += "\n原分工：" + "；".join(f"{old_names.get(uid, uid)}：{content or '未填写'}" for uid, content in previous_split.items())
        handoff += "\n新分工：" + "；".join(f"{name(people[uid])}{'（主负责人）' if uid == payload.owner_id else ''}：{content or '未填写'}" for uid, content in members.items())
    for member in list(row.developers):
        if member.user_id not in members:
            row.developers.remove(member)
    for uid, content in members.items():
        if uid in previous_members:
            if previous_members[uid].responsibility != content:
                previous_members[uid].completed_at = None
                previous_members[uid].completion_note = ""
            previous_members[uid].responsibility = content
        else:
            row.developers.append(DevelopmentMember(user_id=uid, responsibility=content))
    if payload.schedules is not None:
        from digital_work.scheduling import save_assignment_schedules
        handoff += "\n" + save_assignment_schedules(row, payload.schedules, members, user, db)
    row.owner_id, row.due_date, row.estimated_hours = developer.id, payload.due_date, payload.estimated_hours
    row.assigned_at = datetime.now()
    if row.status not in {"developing", "acceptance"} or restart_handoff:
        row.status = "planned"
    flow.record(row, before, "负责人分配", handoff, user, db)
    touch(row)
    from digital_work import notifications
    messages = notifications.prepare(row, user, db) if notify else []
    return save_demand(row, user, db, messages, silent=not notify)


@router.post("/demands/{demand_id}/developers/{member_id}/task")
def member_task(demand_id: int, member_id: int, payload: MemberTaskAction,
                user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    member = next((m for m in row.developers if m.user_id == member_id and m.user_id != row.owner_id), None)
    if not member or not member_task_stage(row):
        raise HTTPException(422, "当前没有可办理的协作分工")
    if payload.action == "complete":
        if user.id != member_id:
            raise HTTPException(403, "只能提交自己承担的分工")
        if member.completed_at:
            raise HTTPException(409, "该分工已提交完成，请刷新")
        member.completed_at = datetime.now()
        member.completion_note = payload.note
        recipient_id = row.owner_id
        title = f"分工已完成 · DW-{row.id} · {row.title}"
        content = f"{name(user)}已提交分工：{member.responsibility}\n交付说明：{payload.note}\n请主负责人汇总交付。"
    else:
        if row.owner_id != user.id and not flow.coordinates(row, user):
            raise HTTPException(403, "仅主负责人或受理负责人可退回协作分工")
        if not member.completed_at:
            raise HTTPException(409, "该分工尚未完成，无需重复退回")
        member.completed_at = None
        member.completion_note = ""
        recipient_id = member.user_id
        title = f"分工需要补充 · DW-{row.id} · {row.title}"
        content = f"分工：{member.responsibility}\n退回说明：{payload.note}"
    audit(row, f"协作分工{'完成' if payload.action == 'complete' else '退回'}｜人员 ID {member_id}\n{content}", user, db)
    from messages.models import Message
    db.add(Message(title=title[:200], content=content + f"\n需求入口：/#/digital-work/index?demand={row.id}",
                   recipient_type="user", recipient_ids=[recipient_id], popup=False, push_feishu=False,
                   is_active=True, sender_id=user.id))
    touch(row)
    return save_demand(row, user, db)


@router.post("/demands/{demand_id}/transfer-feedback")
def transfer_feedback(demand_id: int, payload: FeedbackTransfer,
                      user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if row.status != "acceptance":
        raise HTTPException(422, "仅待验收阶段可转交需求人反馈")
    if row.requester_id != user.id and not flow.coordinates(row, user):
        raise HTTPException(403, "仅当前需求人或受理负责人可转交验收")
    if row.requester_id == payload.requester_id:
        raise HTTPException(422, "请选择实际接收反馈的其他需求人")
    recipient = active_user(payload.requester_id, db)
    if not entry_allowed(recipient, db):
        raise HTTPException(422, "所选需求人尚无数字化需求工具权限，请先授权")
    previous = db.get(User, row.requester_id) if row.requester_id else None
    before = flow.task_state(row)
    row.requester_id = recipient.id
    note = f"需求人：{name(previous) if previous else '待确认'} → {name(recipient)}\n转交说明：{payload.note}"
    flow.record(row, before, "转交需求人反馈", note, user, db)
    from messages.models import Message
    db.add(Message(title=f"待你验收 · DW-{row.id} · {row.title}"[:200],
                   content=f"{name(user)}已将该需求转交给你反馈验收。\n{note}\n请测试后选择验收通过或退回返工。\n需求入口：/#/digital-work/index?demand={row.id}",
                   recipient_type="user", recipient_ids=[recipient.id], popup=False, push_feishu=False,
                   is_active=True, sender_id=user.id))
    touch(row)
    return save_demand(row, user, db)


@router.post("/demands/{demand_id}/transition")
def transition(demand_id: int, payload: Transition, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if payload.status not in flow.actions(row, user):
        raise HTTPException(422, "当前节点不允许此操作；分配由负责人处理，开发由开发人处理，反馈由需求人处理")
    if payload.status in {"planned", "developing", "acceptance"} and not row.owner_id:
        raise HTTPException(422, "请先分配开发人")
    if payload.status == "acceptance" and any(m.user_id != row.owner_id and not m.completed_at for m in row.developers):
        raise HTTPException(422, "还有协作分工未完成，请先汇总各成员交付后提交验收")
    if payload.status == "acceptance":
        acceptance = payload.acceptance if payload.acceptance is not None else row.acceptance
        if not acceptance.strip():
            raise HTTPException(422, "请填写验收标准")
        screenshots = delivery_records.validate(row, payload.delivery, db)
        row.acceptance = acceptance
    before = flow.task_state(row)
    developer_return = payload.status == "submitted" and row.owner_id == user.id and (
        row.status in {"planned", "developing"} or (row.status == "returned" and row.return_target == "developer")
    )
    row.status = payload.status
    if row.status == "returned":
        row.return_target = "requester"
    if row.status == "developing":
        row.started_at = row.started_at or datetime.now()
    if row.status == "acceptance":
        row.progress = 100
        row.delivered_at = datetime.now()
        delivery_records.store(row, payload.delivery, screenshots, user, db)
    action = {"submitted": "补充后重新提交", "returned": "退回运营补充", "developing": "开始开发", "acceptance": "开发完成，提交反馈", "cancelled": "取消任务"}[row.status]
    if developer_return:
        action = "开发人退回负责人确认"
    flow.record(row, before, action, payload.reason, user, db)
    touch(row)
    result = save_demand(row, user, db)
    if row.status == "acceptance":
        result.update(delivery_records.details(row, db))
    return result


@router.post("/demands/{demand_id}/complete-development")
def complete_development(demand_id: int, payload: CompleteDevelopment,
                         user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if row.status != "developing" or row.requester_id != row.owner_id or row.owner_id != user.id:
        raise HTTPException(422, "仅需求人与开发人为同一人的开发中任务可使用合并交付")
    if any(m.user_id != row.owner_id and not m.completed_at for m in row.developers):
        raise HTTPException(422, "还有协作分工未完成，请先汇总各成员交付")
    acceptance = payload.acceptance if payload.acceptance is not None else row.acceptance
    if not (acceptance or "").strip():
        raise HTTPException(422, "请填写验收标准")
    if payload.mode == "self" and not payload.requester_confirmed:
        raise HTTPException(422, "本人验收须明确确认已完成实测并认可本次交付")
    screenshots = delivery_records.validate(row, payload.delivery, db)

    recipient = None
    if payload.mode == "transfer":
        if payload.requester_id == row.requester_id:
            raise HTTPException(422, "请选择实际接收反馈的其他需求人")
        recipient = active_user(payload.requester_id, db)
        if not entry_allowed(recipient, db):
            raise HTTPException(422, "所选需求人尚无数字化需求工具权限，请先授权")

    before = flow.task_state(row)
    now = datetime.now()
    row.acceptance = acceptance
    row.status = "acceptance"
    row.progress = 100
    row.delivered_at = now
    delivery_records.store(row, payload.delivery, screenshots, user, db)
    if recipient:
        row.requester_id = recipient.id
        delivery_note = (
            f"{payload.delivery_note}\n需求人：{name(user)} → {name(recipient)}"
            f"\n转交说明：{payload.transfer_note}"
        )
    else:
        delivery_note = payload.delivery_note
    flow.record(row, before, "开发完成，提交反馈", delivery_note, user, db)

    if payload.mode == "self":
        feedback_before = flow.task_state(row)
        row.status = "done"
        row.completed_at = now
        flow.record(row, feedback_before, "需求人反馈：本人验收通过", payload.feedback_note, user, db)
        db.add(Entry(
            demand_id=row.id,
            kind="feedback",
            content=payload.feedback_note,
            link=payload.link,
            rating=None,
            outcome="accepted",
            author_id=user.id,
            author_name=name(user),
            created_at=now,
        ))
    else:
        from messages.models import Message
        db.add(Message(
            title=f"待你验收 · DW-{row.id} · {row.title}"[:200],
            content=(f"{name(user)}已完成开发并将需求转交给你反馈验收。\n"
                     f"转交说明：{payload.transfer_note}\n请测试后选择验收通过或退回返工。"
                     f"\n需求入口：/#/digital-work/index?demand={row.id}"),
            recipient_type="user",
            recipient_ids=[recipient.id],
            popup=False,
            push_feishu=False,
            is_active=True,
            sender_id=user.id,
        ))
    touch(row)
    result = save_demand(row, user, db)
    result.update(delivery_records.details(row, db))
    return result


@router.post("/demands/{demand_id}/delivery")
def supplement_delivery(demand_id: int, payload: DeliveryUpdate,
                        user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if row.owner_id != user.id or row.status != "acceptance":
        raise HTTPException(403, "仅本需求主开发人可为待验收需求补充交付材料")
    screenshots = delivery_records.validate(row, payload.delivery, db)
    delivery_records.store(row, payload.delivery, screenshots, user, db)
    audit(row, "补充本轮交付材料：页面截图", user, db)
    touch(row)
    result = save_demand(row, user, db, silent=True)
    result.update(delivery_records.details(row, db))
    return result


@router.get("/entries")
def entries(demand_id: int | None = None, kind: str = Query("", max_length=16),
            month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
            page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
            user=Depends(access), db: Session = Depends(get_db)):
    allowed = scoped_demands(user, db).with_entities(Demand.id).subquery()
    query = db.query(Entry, Demand.title).join(Demand, Demand.id == Entry.demand_id).filter(Entry.demand_id.in_(db.query(allowed.c.id)))
    if demand_id:
        demand_or_404(demand_id, user, db)
        query = query.filter(Entry.demand_id == demand_id)
    if kind:
        query = query.filter(Entry.kind == kind)
    if month:
        start, end = month_range(month)
        column = Entry.work_date if kind == "time" else Entry.created_at
        query = query.filter(column >= start, column < end)
    total = query.count()
    rows = query.order_by(Entry.created_at.desc(), Entry.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "items": [{**plain(e), "demand_title": title} for e, title in rows]}


@router.post("/demands/{demand_id}/entries")
def add_entry(demand_id: int, payload: EntryInput, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    if payload.kind == "feedback":
        if row.requester_id != user.id:
            raise HTTPException(403, "仅需求负责人可以填写反馈，主管不能代评")
        if payload.outcome in {"accepted", "rework"}:
            check_version(row, payload.version)
            if row.status != "acceptance":
                raise HTTPException(409, "当前不在待验收状态，请刷新")
            if payload.outcome == "accepted" and (not row.owner_id or not row.acceptance.strip()):
                raise HTTPException(422, "请先确认开发人并补齐验收标准，再提交验收通过")
            if payload.outcome == "accepted":
                delivery_records.require_acceptance(row, payload.requester_confirmed, db)
            before = flow.task_state(row)
            row.status = "done" if payload.outcome == "accepted" else "returned"
            if row.status == "returned":
                row.return_target = "developer"
                row.progress = 0
                for member in row.developers:
                    member.completed_at = None
                    member.completion_note = ""
            row.completed_at = datetime.now() if row.status == "done" else None
            flow.record(row, before, "需求人反馈：" + ("验收通过" if payload.outcome == "accepted" else "退回开发返工"), payload.content, user, db)
    if payload.kind == "time":
        if not is_developer_member(row, user.id):
            raise HTTPException(403, "只有本需求开发成员可登记自己的工时")
        
        db.query(User).filter(User.id == user.id).with_for_update().one()
        used = db.query(func.coalesce(func.sum(Entry.minutes), 0)).filter(Entry.author_id == user.id, Entry.work_date == payload.work_date, Entry.kind == "time").scalar()
        if used + payload.minutes > 1440:
            raise HTTPException(422, "当天累计工时不能超过 24 小时")
        if payload.work_date < row.created_at.date():
            raise HTTPException(422, "工作日期不能早于需求提交日期")
    entry = Entry(**payload.model_dump(exclude={"version", "requester_confirmed"}), demand_id=row.id, author_id=user.id, author_name=name(user))
    db.add(entry)
    touch(row)
    notification = todo_bridge.commit(row, user, db,
        silent=not (payload.kind == 'feedback' and payload.outcome in {'accepted', 'rework'}))
    return {**plain(entry), **({'notification': notification} if notification else {})}


def month_range(month):
    try:
        start = date.fromisoformat(month + "-01")
        end = date(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
    except ValueError:
        raise HTTPException(422, "无效考核月份")
    return start, end


DEVELOPMENT_TIME_ACTIONS = {"开始开发", "开发完成，提交反馈"}


def requested_time_months(value):
    if value:
        months = sorted(set(part.strip() for part in value.split(",") if part.strip()))
    else:
        current = date.today().replace(day=1)
        previous = (current - timedelta(days=1)).replace(day=1)
        months = [previous.strftime("%Y-%m"), current.strftime("%Y-%m")]
    if not months or len(months) > 6:
        raise HTTPException(422, "补录月份须为 1 至 6 个自然月")
    result = []
    current_month = date.today().replace(day=1)
    for month in months:
        start, end = month_range(month)
        if start > current_month:
            raise HTTPException(422, "不能补录未来月份的实际工时")
        result.append((month, start, end))
    return result


def missing_time_backfill(user, db, requested):
    first, last = requested[0][1], requested[-1][2]
    rows = db.query(Demand).filter(
        or_(Demand.owner_id == user.id,
            Demand.developers.any(DevelopmentMember.user_id == user.id)),
        ~Demand.title.startswith("【流程测试】"),
        ~Demand.title.startswith("【流程试运行】"),
    ).order_by(Demand.id).all()
    row_ids = [row.id for row in rows]
    activity = {}

    def record(demand_id, value, label):
        if not value:
            return
        for month, start, end in requested:
            if start <= value.date() < end:
                activity.setdefault((demand_id, month), []).append((value.date(), label))

    for row in rows:
        if row.owner_id == user.id:
            for value, label in ((row.started_at, "开始开发"),
                                 (row.delivered_at, "开发交付"),
                                 (row.completed_at, "验收完成")):
                record(row.id, value, label)
        member = next((item for item in row.developers if item.user_id == user.id), None)
        if member and member.completed_at:
            record(row.id, member.completed_at, "协作交付")
    if row_ids:
        audits = db.query(Entry).filter(
            Entry.demand_id.in_(row_ids), Entry.kind == "audit", Entry.author_id == user.id,
            Entry.created_at >= datetime.combine(first, datetime.min.time()),
            Entry.created_at < datetime.combine(last, datetime.min.time()),
        ).all()
        for entry in audits:
            action = (entry.flow_snapshot or {}).get("action")
            if action in DEVELOPMENT_TIME_ACTIONS:
                record(entry.demand_id, entry.created_at, action)
    existing = set()
    if row_ids:
        for demand_id, work_date in db.query(Entry.demand_id, Entry.work_date).filter(
            Entry.demand_id.in_(row_ids), Entry.kind == "time", Entry.author_id == user.id,
            Entry.work_date >= first, Entry.work_date < last,
        ).all():
            existing.add((demand_id, work_date.strftime("%Y-%m")))
    by_id = {row.id: row for row in rows}
    today = date.today()
    items = []
    for (demand_id, month), events in sorted(activity.items(), key=lambda item: (item[0][1], item[0][0])):
        if (demand_id, month) in existing:
            continue
        row = by_id[demand_id]
        _, start, end = next(value for value in requested if value[0] == month)
        min_date = max(start, row.created_at.date())
        max_date = min(end - timedelta(days=1), today)
        if min_date > max_date:
            continue
        items.append({
            "demand_id": demand_id,
            "title": row.title,
            "month": month,
            "status": row.status,
            "activity": list(dict.fromkeys(label for _, label in events)),
            "min_date": min_date,
            "max_date": max_date,
            "suggested_date": min(max(value for value, _ in events), max_date),
        })
    return items


@router.get("/time-backfill")
def time_backfill(months: str = Query("", max_length=47), user=Depends(access), db: Session = Depends(get_db)):
    if not workspace_developer(user, db):
        raise HTTPException(403, "仅开发人员可补录自己的实际工时")
    requested = requested_time_months(months)
    return {"months": [month for month, _, _ in requested],
            "items": missing_time_backfill(user, db, requested)}


@router.post("/time-backfill")
def save_time_backfill(payload: TimeBackfillInput, user=Depends(access), db: Session = Depends(get_db)):
    if not workspace_developer(user, db):
        raise HTTPException(403, "仅开发人员可补录自己的实际工时")
    db.query(User).filter(User.id == user.id).with_for_update().one()
    requested = requested_time_months(",".join(dict.fromkeys(item.month for item in payload.items)))
    candidates = {(item["demand_id"], item["month"]): item
                  for item in missing_time_backfill(user, db, requested)}
    rows = {row.id: row for row in db.query(Demand).filter(
        Demand.id.in_([item.demand_id for item in payload.items])).with_for_update().all()}
    day_additions = {}
    for item in payload.items:
        candidate = candidates.get((item.demand_id, item.month))
        row = rows.get(item.demand_id)
        if not candidate or not row or not is_developer_member(row, user.id):
            raise HTTPException(409, "待补工时已变化，请刷新后重新填写")
        if not (candidate["min_date"] <= item.work_date <= candidate["max_date"]):
            raise HTTPException(422, f"DW-{item.demand_id} 的工作日期不在可补录范围内")
        day_additions[item.work_date] = day_additions.get(item.work_date, 0) + item.minutes
    for work_date, minutes in day_additions.items():
        used = db.query(func.coalesce(func.sum(Entry.minutes), 0)).filter(
            Entry.author_id == user.id, Entry.work_date == work_date, Entry.kind == "time").scalar()
        if used + minutes > 1440:
            raise HTTPException(422, f"{work_date} 当天累计工时不能超过 24 小时")
    for item in payload.items:
        row = rows[item.demand_id]
        db.add(Entry(demand_id=row.id, kind="time", author_id=user.id, author_name=name(user),
                     content=f"补录 {item.month} 实际开发工时", work_date=item.work_date,
                     minutes=item.minutes))
        touch(row)
    db.commit()
    return {"saved": len(payload.items)}


def review_query(user, db):
    query = db.query(Review)
    if not is_admin(user):
        query = query.filter(or_(Review.subject_id == user.id, Review.reviewer_id == user.id))
    return query


def score_result(row):
    if row.self_scores is None or row.reviewer_scores is None:
        return None
    weight = .2 if row.template == "employee" else .5
    return round(sum(row.self_scores.values()) * weight + sum(row.reviewer_scores.values()) * (1 - weight), 2)


def review_data(row, user, db):
    names = dict(db.query(User.id, User.full_name).all())
    return {**plain(row), "subject_name": names.get(row.subject_id, "已离职人员"),
            "reviewer_name": names.get(row.reviewer_id, "已离职人员"), "score": score_result(row),
            "can_self": row.subject_id == user.id and row.status == "draft",
            "can_review": row.reviewer_id == user.id and row.status == "draft"}


def revision(row, action, user, db):
    snapshot = {"version": row.version, "status": row.status, "self_scores": row.self_scores,
                "reviewer_scores": row.reviewer_scores, "self_comment": row.self_comment,
                "reviewer_comment": row.reviewer_comment, "score": score_result(row)}
    db.add(ReviewRevision(review_id=row.id, author_id=user.id, author_name=name(user), action=action, snapshot=snapshot))


@router.get("/reviews")
def reviews(month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user=Depends(access), db: Session = Depends(get_db)):
    month_range(month)
    return [review_data(r, user, db) for r in review_query(user, db).filter(Review.month == month).order_by(Review.id).all()]


@router.post("/reviews")
def create_review(payload: ReviewCreate, user=Depends(access), db: Session = Depends(get_db)):
    month_range(payload.month)
    if not manager(user, db):
        raise HTTPException(403, "仅主管或管理员可建立考核")
    subject = active_user(payload.subject_id, db)
    reviewer = active_user(payload.reviewer_id, db)
    if subject.id == reviewer.id:
        raise HTTPException(422, "上级评分人不能是被考核人本人")
    if not is_admin(user):
        if payload.subject_id not in team(user, db) or reviewer.id != user.id or payload.template != "employee" or _get_user_head_dept_ids(subject, db):
            raise HTTPException(403, "主管仅可建立自己评分的范围内员工考核；主管考核由管理员指定经理")
    
    if not is_admin(reviewer):
        from portal.router import get_user_visible_menu_keys
        if "digital_work" not in get_user_visible_menu_keys(reviewer, db):
            raise HTTPException(422, "请先给评分人授予数字化工作台菜单权限")
    row = Review(**payload.model_dump())
    db.add(row)
    try:
        db.flush()
        revision(row, "create", user, db)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "该人员本月已有考核记录")
    return review_data(row, user, db)


@router.get("/historical-reviews")
def historical_reviews(month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user=Depends(access), db: Session = Depends(get_db)):
    month_range(month)
    query = db.query(HistoricalReview).filter(HistoricalReview.month == month)
    if not is_admin(user):
        query = query.filter(or_(HistoricalReview.subject_id == user.id, HistoricalReview.reviewer_id == user.id))
    names = dict(db.query(User.id, User.full_name).all())
    return [{"id": r.id, "source_code": r.source_code,
             "subject_name": names.get(r.subject_id, "已离职人员"),
             "reviewer_name": names.get(r.reviewer_id, "已离职人员"),
             **historical_fields(r.snapshot)} for r in query.order_by(HistoricalReview.id).all()]


@router.put("/reviews/{review_id}")
def update_review(review_id: int, payload: ReviewUpdate, user=Depends(access), db: Session = Depends(get_db)):
    row = review_query(user, db).filter(Review.id == review_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "考核不存在或无权访问")
    check_version(row, payload.version)
    if row.status != "draft":
        raise HTTPException(409, "考核已确认，不可覆盖历史评分")
    required_uid = row.subject_id if payload.action == "self" else row.reviewer_id
    if user.id != required_uid:
        raise HTTPException(403, "只能本人自评或由指定上级评分")
    if payload.action == "finalize":
        if score_result(row) is None or not row.self_comment or not row.reviewer_comment:
            raise HTTPException(422, "请先完成两方五项评分及评价依据")
        row.status = "finalized"
    else:
        if payload.scores is None or not payload.comment.strip():
            raise HTTPException(422, "五项评分和评价依据必填")
        field = "self" if payload.action == "self" else "reviewer"
        setattr(row, field + "_scores", payload.scores.model_dump())
        setattr(row, field + "_comment", payload.comment)
    touch(row)
    revision(row, payload.action, user, db)
    db.commit()
    return review_data(row, user, db)


@router.get("/reviews/{review_id}/evidence")
def evidence(review_id: int, user=Depends(access), db: Session = Depends(get_db)):
    row = review_query(user, db).filter(Review.id == review_id).first()
    if not row:
        raise HTTPException(404, "考核不存在或无权访问")
    start, end = month_range(row.month)
    
    demand_ids = db.query(Demand.id).filter(Demand.owner_id == row.subject_id).subquery()
    in_scope = Entry.demand_id.in_(db.query(demand_ids.c.id))
    time_query = db.query(Entry).filter(in_scope, Entry.kind == "time", Entry.author_id == row.subject_id, Entry.work_date >= start, Entry.work_date < end)
    minutes = time_query.with_entities(func.coalesce(func.sum(Entry.minutes), 0)).scalar()
    completed = db.query(Demand).filter(Demand.owner_id == row.subject_id, Demand.completed_at >= start, Demand.completed_at < end).all()
    feedback = db.query(Entry).filter(in_scope, Entry.kind == "feedback", Entry.created_at >= start, Entry.created_at < end).order_by(Entry.id.desc()).all()
    revisions = db.query(ReviewRevision).filter(ReviewRevision.review_id == row.id).order_by(ReviewRevision.id).all()
    return {"minutes": minutes, "completed": [{"id": d.id, "title": d.title, "due_date": d.due_date, "completed_at": d.completed_at} for d in completed],
            "feedback": [plain(e) for e in feedback], "history": [plain(r) for r in revisions],
            "note": "工时按工作日期、交付按验收完成日期、反馈按记录日期归月；依据不自动换算绩效分。需求归属按当前开发人。"}



TEAM_FIELDS = ("id", "title", "priority", "status", "progress", "owner_id", "due_date",
               "created_at", "updated_at", "assigned_at", "started_at", "delivered_at", "completed_at", "return_target")


def team_progress_data(row, user, names):
    data = {key: getattr(row, key) for key in TEAM_FIELDS}
    data.update(development_data(row, names))
    state = flow.describe(row, user, names)
    data.update({key: state[key] for key in ("coordinator_name", "current_handler_name", "task_stage", "task_action")})
    data.update(requester_name=names.get(row.requester_id) or "待确认", owner_name=names.get(row.owner_id) or "待分配",
                can_handle=flow.coordinates(row, user) or is_developer_member(row, user.id) or user.id in {row.requester_id, row.created_by},
                overdue=bool(row.due_date and row.due_date < date.today() and row.status not in {"done", "cancelled"}))
    return data


def testing_time(row, db):
    events = db.query(Entry).filter(Entry.demand_id == row.id, Entry.kind == "audit").order_by(Entry.id).all()
    return next((e.created_at for e in events if (e.flow_snapshot or {}).get("action") == "开始测试"
                 and (not row.delivered_at or e.created_at >= row.delivered_at)), None)


@router.post("/demands/{demand_id}/start-testing")
def start_testing(demand_id: int, payload: FollowUp, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if row.requester_id != user.id or row.status != "acceptance" or not row.owner_id or not row.acceptance.strip():
        raise HTTPException(403, "仅需求人可对已交付且验收标准齐全的需求开始测试")
    if not testing_time(row, db):
        flow.record(row, flow.task_state(row), "开始测试", payload.content, user, db)
        touch(row)
        db.commit()
    return detail(demand_id, user, db)


@router.post("/demands/{demand_id}/follow-up")
def follow_up(demand_id: int, payload: FollowUp, user=Depends(access), db: Session = Depends(get_db)):
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if row.requester_id != user.id or row.status != "done":
        raise HTTPException(403, "仅需求人可为已归档需求建立问题跟进")
    issue = Demand(title=f"[DW-{row.id} 后续问题] {row.title}"[:200], description=payload.content,
                   requester_id=user.id, created_by=user.id, coordinator_id=flow.intake_user_id(db),
                   status="submitted", priority=row.priority, return_target="requester")
    db.add(issue)
    db.flush()
    flow.record(issue, (None, "待提交", ""), "运营提交", f"关联原需求 DW-{row.id}；{payload.content}", user, db)
    flow.record(row, flow.task_state(row), "后续问题", f"已建立跟进需求 DW-{issue.id}；{payload.content}", user, db)
    touch(row)
    return save_demand(issue, user, db)


@router.get("/workload")
def workload(user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not (manager(user, db) or user.id == flow.intake_user_id(db)):
        raise HTTPException(403, "仅管理人员可查看成员工时汇总")
    ids = None if is_admin(user) or user.id == flow.intake_user_id(db) else team(user, db)
    query = db.query(Demand).filter(Demand.owner_id.isnot(None))
    if ids is not None:
        query = query.filter(Demand.owner_id.in_(ids))
    names = {u.id: name(u) for u in db.query(User).all()}
    groups = {}
    for row in query.all():
        item = groups.setdefault(row.owner_id, {"id": row.owner_id, "name": names.get(row.owner_id, "已离职人员"),
            "total": 0, "planned": 0, "developing": 0, "acceptance": 0, "done": 0, "returned": 0,
            "overdue": 0, "estimated_hours": 0, "minutes": 0, "time_entries": 0})
        item["total"] += 1
        if row.status in {"planned", "developing", "acceptance", "done", "returned"}:
            item[row.status] += 1
        item["overdue"] += int(bool(row.due_date and row.due_date < date.today() and row.status not in {"done", "cancelled"}))
        item["estimated_hours"] += float(row.estimated_hours or 0)
    times = db.query(Entry.author_id, func.sum(Entry.minutes), func.count(Entry.id)).filter(Entry.kind == "time")
    if ids is not None:
        times = times.filter(Entry.author_id.in_(ids))
    for uid, minutes, count in times.group_by(Entry.author_id).all():
        item = groups.setdefault(uid, {"id": uid, "name": names.get(uid, "已离职人员"),
            "total": 0, "planned": 0, "developing": 0, "acceptance": 0, "done": 0, "returned": 0,
            "overdue": 0, "estimated_hours": 0, "minutes": 0, "time_entries": 0})
        item.update(minutes=minutes, time_entries=count)
    return sorted(groups.values(), key=lambda item: (-item["developing"], -item["total"], item["id"]))


@router.get("/performance")
def performance(month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                include_trials: bool = False,
                user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not (manager(user, db) or user.id == flow.intake_user_id(db)):
        raise HTTPException(403, "仅管理人员可查看月度绩效汇总")
    from digital_work.performance import monthly_report
    start, end = month_range(month)
    ids = None if is_admin(user) or user.id == flow.intake_user_id(db) else team(user, db)
    return {"month": month, "scope": "全部部门" if ids is None else "管理范围内人员",
            **monthly_report(db, start, end, ids, include_trials)}


@router.get("/roi")
def roi(include_trials: bool = False, user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not can_view_roi(user, db):
        raise HTTPException(403, "仅管理员或受理负责人可查看投入产出")
    from digital_work.roi import roi_report
    return roi_report(db, include_trials=include_trials)


@router.get("/cycle-times")
def cycle_times(month: str = Query("", pattern=r"^(|\d{4}-(0[1-9]|1[0-2]))$"),
                page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                user=Depends(access), db: Session = Depends(get_db)):
    if not can_view_cycles(user):
        raise HTTPException(403, "无权查看周期统计")
    from collections import defaultdict
    from digital_work.cycle_times import calculate, PHASES
    query = scoped_demands(user, db)
    if month:
        start, end = month_range(month)
        query = query.filter(Demand.created_at >= start, Demand.created_at < end)
    rows = query.order_by(Demand.created_at.desc(), Demand.id.desc()).all()
    grouped = defaultdict(list)
    if rows:
        for event in db.query(Entry).filter(Entry.demand_id.in_([r.id for r in rows]), Entry.flow_snapshot.isnot(None)).all():
            grouped[event.demand_id].append(event)
    now = datetime.now()
    items = [{"id": r.id, "title": r.title, "status": r.status,
              "cycle_times": calculate(r, grouped[r.id], now)} for r in rows]
    completed = [item["cycle_times"] for item in items if item["status"] == "done" and item["cycle_times"]["complete"]]
    count = len(completed)
    phase_samples = {
        key: [cycle for cycle in completed if key != "feedback" or not cycle["self_accepted"]]
        for key in PHASES
    }
    return {"total": len(items), "items": items[(page-1)*page_size:page*page_size], "phases": PHASES,
            "summary": {"completed_samples": count,
                        "incomplete_records": sum(not item["cycle_times"]["complete"] for item in items),
                        "average_total_seconds": sum(c["total_seconds"] for c in completed)/count if count else None,
                        "phase_samples": {key: len(values) for key, values in phase_samples.items()},
                        "average_seconds": {key: (sum(c["seconds"][key] for c in values)/len(values) if values else None)
                                            for key, values in phase_samples.items()}}}


@router.get("/developer-progress")
def developer_progress(user=Depends(access), db: Session = Depends(get_db)):
    if not can_view_cycles(user):
        raise HTTPException(403, "无权查看开发人进度监督")
    from collections import defaultdict
    from digital_work.cycle_times import calculate
    rows = scoped_demands(user, db).filter(Demand.owner_id.isnot(None)).order_by(Demand.created_at.desc(), Demand.id.desc()).all()
    grouped = defaultdict(list)
    if rows:
        for event in db.query(Entry).filter(Entry.demand_id.in_([r.id for r in rows]), Entry.flow_snapshot.isnot(None)).all():
            grouped[event.demand_id].append(event)
    names = {u.id: name(u) for u in db.query(User).all()}
    now = datetime.now()
    return {"items": [{**team_progress_data(row, user, names),
                       "cycle_times": calculate(row, grouped[row.id], now)} for row in rows]}


@router.get("/team-progress")
def team_progress(owner_id: int | None = Query(None, ge=0), q: str = Query("", max_length=200),
                  requester_mine: bool = False,
                  status: str = Query("", max_length=24), overdue: bool = False, include_closed: bool = False,
                  page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                  user=Depends(access), db: Session = Depends(get_db)):
    if not requester_mine and not workspace_allowed(user, db):
        raise HTTPException(403, "请在我的需求查看本人进展")
    query = db.query(Demand)
    if requester_mine:
        query = query.filter(Demand.requester_id == user.id)
    if not include_closed:
        query = query.filter(Demand.status.notin_(["done", "cancelled"]))
    if q.strip():
        query = query.filter(Demand.title.contains(q.strip(), autoescape=True))
    if status:
        query = query.filter(Demand.status == status)
    if overdue:
        query = query.filter(Demand.due_date < date.today(), Demand.status.notin_(["done", "cancelled"]))
    names = {u.id: name(u) for u in db.query(User).all()}
    
    groups = query.with_entities(Demand.owner_id, func.count(Demand.id)).group_by(Demand.owner_id).all()
    grouped_counts = dict(groups)
    collaborators = (db.query(DevelopmentMember.user_id, func.count(DevelopmentMember.demand_id))
                     .join(Demand, Demand.id == DevelopmentMember.demand_id)
                     .filter(DevelopmentMember.demand_id.in_(query.with_entities(Demand.id)),
                             DevelopmentMember.user_id != Demand.owner_id)
                     .group_by(DevelopmentMember.user_id).all())
    for uid, count in collaborators:
        grouped_counts[uid] = grouped_counts.get(uid, 0) + count
    groups = grouped_counts.items()
    developers = sorted([{"id": uid or 0, "name": names.get(uid) or "待分配", "count": count} for uid, count in groups], key=lambda item: (-item["count"], item["id"]))
    if owner_id is not None:
        query = query.filter(Demand.owner_id.is_(None) if owner_id == 0 else or_(Demand.owner_id == owner_id, Demand.developers.any(user_id=owner_id)))
    total = query.count()
    
    rows = query.order_by(Demand.created_at.desc(), Demand.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    events = db.query(Entry).filter(Entry.demand_id.in_([r.id for r in rows]), Entry.kind == "audit").order_by(Entry.id).all() if rows else []
    items = []
    for row in rows:
        item = team_progress_data(row, user, names)
        item["testing_started_at"] = next((e.created_at for e in events if e.demand_id == row.id
            and (e.flow_snapshot or {}).get("action") == "开始测试"
            and (not row.delivered_at or e.created_at >= row.delivered_at)), None)
        items.append(item)
    return {"total": total, "developers": developers, "items": items}


@router.get("/team-progress-summary")
def team_progress_summary(owner_id: int | None = Query(None, ge=0), requester_mine: bool = False,
                          week_end: date | None = None, user=Depends(access), db: Session = Depends(get_db)):
    if not requester_mine and not workspace_allowed(user, db):
        raise HTTPException(403, "请在我的需求查看本人进展")
    from digital_work.progress_summary import summarize
    return summarize(db, owner_id, user.id if requester_mine else None, week_end or date.today())


@router.get("/overview")
def department_overview(user=Depends(workspace_access), db: Session = Depends(get_db)):
    names = {u.id: name(u) for u in db.query(User).all()}
    result = {}
    for key, column in (("developers", Demand.owner_id), ("requesters", Demand.requester_id)):
        members = {}
        for uid, status, count in db.query(column, Demand.status, func.count(Demand.id)).group_by(column, Demand.status).all():
            item = members.setdefault(uid, {"id": uid or 0, "name": names.get(uid) or ("待分配" if key == "developers" else "需求人待确认"), "total": 0, "counts": {}})
            item["counts"][status] = count
            item["total"] += count
        result[key] = sorted(members.values(), key=lambda p: (-p["total"], p["id"]))
    month_assigned, month_completed = monthly_developer_counts(db)
    monthly_history = developer_month_history(
        db, [item["id"] for item in result["developers"] if item["id"]]
    )
    for item in result["developers"]:
        item["month_assigned"] = month_assigned.get(item["id"], 0)
        item["month_completed"] = month_completed.get(item["id"], 0)
        item["month_history"] = monthly_history.get(item["id"], [])
    personal = workspace_developer(user, db) and user.id != flow.intake_user_id(db)
    if personal:
        result["developers"] = [item for item in result["developers"] if item["id"] == user.id]
        result["requesters"] = []
    result["counts"] = dict(db.query(Demand.status, func.count(Demand.id)).group_by(Demand.status).all())
    if personal:
        result["counts"] = result["developers"][0]["counts"] if result["developers"] else {}
    return result


@router.get("/team-progress/{demand_id}")
def team_progress_detail(demand_id: int, user=Depends(access), db: Session = Depends(get_db)):
    query = db.query(Demand) if workspace_allowed(user, db) else scoped_demands(user, db)
    row = query.filter(Demand.id == demand_id).first()
    if row is None:
        raise HTTPException(404, "需求不存在")
    names = {u.id: name(u) for u in db.query(User).all()}
    data = team_progress_data(row, user, names)
    data["description"] = row.description
    data["acceptance"] = row.acceptance
    data["testing_started_at"] = testing_time(row, db)
    
    data["communication"] = [plain(e) for e in db.query(Entry).filter(Entry.demand_id == row.id, Entry.kind == "communication").order_by(Entry.id).all()]
    data["flow_history"] = [plain(e) for e in db.query(Entry).filter(Entry.demand_id == row.id, Entry.kind == "audit", Entry.flow_snapshot.isnot(None)).order_by(Entry.id).all() if e.flow_snapshot]
    return data


CAPACITY_STATUSES = {"planned", "developing", "returned", "acceptance"}


def monthly_developer_counts(db, owner_ids=None):
    now = datetime.now()
    start = datetime(now.year, now.month, 1)
    end = datetime(now.year + int(now.month == 12), 1 if now.month == 12 else now.month + 1, 1)

    def grouped(column):
        query = db.query(Demand.owner_id, func.count(Demand.id)).filter(
            Demand.owner_id.isnot(None), column >= start, column < end,
        )
        if owner_ids is not None:
            query = query.filter(Demand.owner_id.in_(owner_ids))
        return dict(query.group_by(Demand.owner_id).all())

    return grouped(Demand.assigned_at), grouped(Demand.completed_at)


def developer_month_history(db, owner_ids, months=6):
    now = datetime.now()
    current_index = now.year * 12 + now.month - 1

    def boundary(offset):
        index = current_index + offset
        return datetime(index // 12, index % 12 + 1, 1)

    starts = [boundary(offset) for offset in range(1 - months, 1)]
    end = boundary(1)
    keys = [start.strftime("%Y-%m") for start in starts]
    history = {
        uid: [
            {"month": key, "assigned": 0, "delivered": 0, "completed": 0}
            for key in keys
        ]
        for uid in owner_ids
    }
    positions = {key: index for index, key in enumerate(keys)}
    for field, metric in (
        (Demand.assigned_at, "assigned"),
        (Demand.delivered_at, "delivered"),
        (Demand.completed_at, "completed"),
    ):
        rows = db.query(Demand.owner_id, field).filter(
            Demand.owner_id.in_(owner_ids), field >= starts[0], field < end
        ).all()
        for owner_id, timestamp in rows:
            position = positions.get(timestamp.strftime("%Y-%m"))
            if position is not None:
                history[owner_id][position][metric] += 1
    return history


def capacity_demands(user_id, db, lock=False):
    query = db.query(Demand).filter(
        Demand.owner_id == user_id,
        or_(Demand.status.in_(["planned", "developing", "acceptance"]),
            and_(Demand.status == "returned", Demand.return_target == "developer")),
    )
    return (query.with_for_update() if lock else query).all()


def capacity_board_data(user, db):
    from digital_work.models import DevelopmentSchedule
    personal = not can_view_cycles(user)
    query = db.query(Demand).filter(
        Demand.owner_id.isnot(None),
        or_(Demand.status.in_(["planned", "developing", "acceptance"]),
            and_(Demand.status == "returned", Demand.return_target == "developer")),
    )
    if personal:
        query = query.filter(Demand.owner_id == user.id)
    rows = query.all()
    names = {u.id: name(u) for u in db.query(User).filter(User.is_active.is_(True)).all()}
    schedules = {(item.demand_id, item.user_id): item for item in db.query(DevelopmentSchedule).filter(
        DevelopmentSchedule.demand_id.in_([row.id for row in rows])
    ).all()} if rows else {}
    roster = [user] if personal else digital_developers(db).order_by(User.full_name).all()
    people = {person.id: {
        "id": person.id,
        "name": name(person),
        "counts": {key: 0 for key in CAPACITY_STATUSES},
        "overdue": 0,
        "unestimated": 0,
        "schedulable_count": 0,
        "confirmed_count": 0,
        "confirmed_through": None,
        "tasks": [],
    } for person in roster}
    owner_ids = set(people) | {row.owner_id for row in rows}
    month_assigned, month_completed = monthly_developer_counts(db, owner_ids)
    priority_order = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    status_order = {"developing": 0, "returned": 1, "planned": 2, "acceptance": 3}

    def task_sort_key(item):
        schedule = item["schedule"]
        if item["status"] == "acceptance":
            schedule_group = 3
        elif (schedule and schedule.get("confirmed")
              and schedule.get("remaining_hours", 0) > 0
              and schedule.get("start_date") and schedule.get("end_date")):
            schedule_group = 0
        elif schedule and schedule.get("confirmed") and schedule.get("remaining_hours") == 0:
            schedule_group = 2
        else:
            schedule_group = 1
        return (
            schedule_group,
            schedule.get("start_date") if schedule and schedule.get("start_date") else date.max,
            schedule.get("end_date") if schedule and schedule.get("end_date") else date.max,
            status_order.get(item["status"], 9),
            item["due_date"] is None,
            item["due_date"] or date.max,
            priority_order.get(item["priority"], 9),
            item["created_at"],
            item["id"],
        )

    for row in rows:
        person = people.setdefault(row.owner_id, {
            "id": row.owner_id,
            "name": names.get(row.owner_id, "已离职人员"),
            "counts": {key: 0 for key in CAPACITY_STATUSES},
            "overdue": 0,
            "unestimated": 0,
            "schedulable_count": 0,
            "confirmed_count": 0,
            "confirmed_through": None,
            "tasks": [],
        })
        person["counts"][row.status] += 1
        overdue = bool(row.due_date and row.due_date < date.today() and row.status != "acceptance")
        person["overdue"] += int(overdue)
        schedulable = row.status != "acceptance"
        schedule = schedules.get((row.id, row.owner_id))
        remaining = float(schedule.remaining_hours) if schedule and schedule.remaining_hours is not None else float(row.estimated_hours or 0)
        if schedulable:
            person["schedulable_count"] += 1
            deferred = bool(schedule and schedule.confirmed and remaining == 0)
            person["unestimated"] += int(remaining <= 0 and not deferred)
            confirmed = bool(schedule and schedule.confirmed and (
                deferred or (schedule.start_date and schedule.end_date and remaining > 0)
            ))
            person["confirmed_count"] += int(confirmed)
            if confirmed and schedule.end_date and (
                person["confirmed_through"] is None
                or schedule.end_date > person["confirmed_through"]
            ):
                person["confirmed_through"] = schedule.end_date
        person["tasks"].append({
            "id": row.id,
            "title": row.title,
            "status": row.status,
            "priority": row.priority,
            "progress": row.progress,
            "version": row.version,
            "created_at": row.created_at,
            "started_at": row.started_at,
            "due_date": row.due_date,
            "estimated_hours": float(row.estimated_hours or 0),
            "remaining_hours": remaining,
            "overdue": overdue,
            "schedulable": schedulable,
            "schedule": plain(schedule) if schedule else None,
        })
    for person in people.values():
        person["month_assigned"] = month_assigned.get(person["id"], 0)
        person["month_completed"] = month_completed.get(person["id"], 0)
        
        person["tasks"].sort(key=task_sort_key)
    return {"people": sorted(people.values(), key=lambda item: (
        -item["counts"]["developing"],
        -item["counts"]["planned"],
        item["name"],
    ))}


def validate_capacity_plan(user_id, payload, user, db, lock=False):
    rows = capacity_demands(user_id, db, lock=lock)
    schedulable = {row.id: row for row in rows if row.status != "acceptance"}
    requested = [item.demand_id for item in payload.items]
    if set(requested) != set(schedulable):
        raise HTTPException(422, "请完整保留该开发人的当前开发及待开发队列")
    for item in payload.items:
        row = schedulable[item.demand_id]
        if not flow.coordinates(row, user):
            raise HTTPException(403, "仅受理负责人或管理员可确认排期")
        check_version(row, item.version)
    from company_calendar.rules import load_overrides
    from digital_work.models import DevelopmentSchedule
    from digital_work.scheduling import build_capacity_plan
    overrides = load_overrides(db, payload.start_date)
    plan = build_capacity_plan(
        payload.items, payload.start_date, payload.daily_hours, overrides
    )
    active_ids = [
        row.id for row in schedulable.values()
        if row.status in {"developing", "returned"}
    ]
    existing_starts = {
        item.demand_id: item.start_date
        for item in db.query(DevelopmentSchedule).filter(
            DevelopmentSchedule.user_id == user_id,
            DevelopmentSchedule.demand_id.in_(active_ids),
        ).all()
    } if active_ids else {}
    for item in plan:
        row = schedulable[item["demand_id"]]
        if row.status not in {"developing", "returned"} or not item["start_date"]:
            continue
        actual_start = row.started_at.date() if row.started_at else None
        preserved_start = actual_start or existing_starts.get(row.id)
        if preserved_start and preserved_start < item["start_date"]:
            item["start_date"] = preserved_start
    return schedulable, plan


@router.get("/capacity-board")
def capacity_board(user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not can_view_cycles(user) and not workspace_developer(user, db):
        raise HTTPException(403, "无权查看开发负荷与排期")
    return capacity_board_data(user, db)


@router.post("/capacity-board/{user_id}/preview")
def preview_capacity_board(user_id: int, payload: CapacityPlanInput,
                           user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not can_view_cycles(user):
        raise HTTPException(403, "无权核实开发排期")
    active_developer(user_id, db)
    _, plan = validate_capacity_plan(user_id, payload, user, db)
    return {
        "items": plan,
        "through": max(
            (item["end_date"] for item in plan if item["end_date"]),
            default=None,
        ),
        "calendar_basis": "company_calendar",
    }


@router.put("/capacity-board/{user_id}")
def confirm_capacity_board(user_id: int, payload: CapacityPlanInput,
                           user=Depends(workspace_access), db: Session = Depends(get_db)):
    if not can_view_cycles(user):
        raise HTTPException(403, "无权核实开发排期")
    active_developer(user_id, db)
    rows, plan = validate_capacity_plan(user_id, payload, user, db, lock=True)
    from digital_work.scheduling import save_schedule
    from digital_work.schemas import ScheduleInput
    note = payload.note or f"整组排期确认：每日可开发 {payload.daily_hours:g} 小时"
    for item in plan:
        row = rows[item["demand_id"]]
        schedule = ScheduleInput(
            user_id=user_id,
            expected_date=row.due_date,
            start_date=item["start_date"],
            end_date=item["end_date"],
            remaining_hours=item["remaining_hours"],
            confirmed=True,
            note=note,
        )
        audit(row, "整组排期确认\n" + save_schedule(row, schedule, user, db), user, db)
        touch(row)
    db.commit()
    return capacity_board_data(user, db)


@router.get("/scheduling-context")
def scheduling_context(demand_id: int, user_id: int, user=Depends(workspace_access), db: Session = Depends(get_db)):
    from digital_work.models import DevelopmentSchedule
    target = demand_or_404(demand_id, user, db)
    if not flow.coordinates(target, user):
        raise HTTPException(403, "仅受理负责人或管理员可查看分配排期")
    person = active_developer(user_id, db)
    rows = scoped_demands(user, db).filter(
        or_(Demand.owner_id == user_id, Demand.developers.any(DevelopmentMember.user_id == user_id)),
        Demand.status.notin_(["done", "cancelled"]), Demand.id != demand_id,
    ).order_by(Demand.created_at, Demand.id).all()
    schedules = {p.demand_id: plain(p) for p in db.query(DevelopmentSchedule).filter(
        DevelopmentSchedule.user_id == user_id, DevelopmentSchedule.demand_id.in_([r.id for r in rows] + [demand_id])).all()}
    items = []
    for row in rows:
        member = next((m for m in row.developers if m.user_id == user_id), None)
        if row.owner_id != user_id and member and member.completed_at:
            continue
        items.append(dict(id=row.id, title=row.title, status=row.status, due_date=row.due_date,
                          version=row.version, return_target=row.return_target,
                          estimated_hours=float(row.estimated_hours or 0),
                          schedule=schedules.get(row.id), can_edit=flow.coordinates(row, user)))
    return dict(user_id=user_id, name=name(person), items=items, current=schedules.get(demand_id),
                full_visibility=is_admin(user))


from digital_work.schemas import ScheduleUpdate


@router.put("/demands/{demand_id}/schedule")
def update_schedule(demand_id: int, payload: ScheduleUpdate, user=Depends(workspace_access), db: Session = Depends(get_db)):
    from digital_work.scheduling import save_schedule
    row = demand_or_404(demand_id, user, db, lock=True)
    check_version(row, payload.version)
    if not flow.coordinates(row, user):
        raise HTTPException(403, "仅受理负责人或管理员可核实排期")
    if row.status in {"done", "cancelled"} or not is_developer_member(row, payload.user_id):
        raise HTTPException(422, "仅可核实当前开发人员的未结束任务")
    audit(row, save_schedule(row, payload, user, db), user, db)
    touch(row)
    db.commit()
    return {"version": row.version}
