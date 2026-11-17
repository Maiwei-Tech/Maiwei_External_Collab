"""人工加急分工。读操作不补建旧分工，不改变现场作业事实。"""
from datetime import datetime
import hashlib
import json
from uuid import uuid4, uuid5, UUID

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import and_, case, func, literal, or_, select, union_all
from sqlalchemy.exc import IntegrityError

from .assignment_models import WarehouseUrgencyAssignment as Assignment, WarehouseUrgencyAssignmentEvent as Event
from .models import WarehousePoUrgency as PoFlag
from purchase_warehouse.qc.models import WarehouseQcUrgentFlag as BoxFlag
from purchase_warehouse.receiving.models import WarehousePackage as Package


def _who(user):
    return int(user.id), (getattr(user, "full_name", None) or getattr(user, "username", None) or str(user.id))


def _users_with_menu(db, menu_key):
    """复用现役菜单的用户/多部门 ACL 语义；在限窗前过滤，避免逐人查其他业务权限。"""
    from auth.models import Department, Role, User
    from portal.models import MenuDeptAcl, MenuUserAcl

    departments = select(MenuDeptAcl.department_id).where(MenuDeptAcl.menu_key == menu_key)
    explicit_users = select(MenuUserAcl.user_id).where(MenuUserAcl.menu_key == menu_key)
    return db.query(User).filter(User.is_active.is_(True), or_(
        User.role.has(Role.code == "admin"), User.id.in_(explicit_users),
        User.departments.any(Department.id.in_(departments)),
        and_(~User.departments.any(), User.department_id.in_(departments))))


def can_manage(db, user):
    from auth.utils import is_admin
    from auth.models import User

    return is_admin(user) or _users_with_menu(db, "warehouse_admin").filter(User.id == user.id).first() is not None


def eligible_user(db, user_id):
    from auth.models import User

    row = _users_with_menu(db, "warehouse_qc").filter(User.id == user_id).first()
    if row is None:
        raise HTTPException(400, "负责人不存在、已停用或没有质检权限，请重新选择")
    return row


def _active_clause(kind):
    if kind == "po":
        return and_(PoFlag.active_order_sn.isnot(None), PoFlag.cancelled_at.is_(None), PoFlag.completed_at.is_(None))
    return and_(BoxFlag.cancelled_at.is_(None), Package.status.in_(("已签收", "质检中")))


def _describe(kind, flag, package=None):
    active = (bool(flag.active_order_sn) and not flag.cancelled_at and not flag.completed_at) if kind == "po" else (
        flag.cancelled_at is None and package.status in ("已签收", "质检中"))
    return {"kind": kind, "id": flag.id, "active": bool(active),
            "label": flag.order_sn if kind == "po" else (flag.logistics_no or f"箱#{flag.package_id}"),
            "package_id": None if kind == "po" else flag.package_id,
            "package_status": package.status if kind == "package" else None,
            "scope": ("整单" if flag.whole_order else "、".join(t["sku"] for t in flag.targets)) if kind == "po" else "本箱",
            "reason": flag.reason, "marked_by": flag.marked_by, "marked_by_name": flag.marked_by_name,
            "marked_at": flag.marked_at.isoformat() if flag.marked_at else None}


def source_context(db, kind, source_id, *, lock=False):
    model = PoFlag if kind == "po" else BoxFlag
    row = db.get(model, source_id)
    if row is None:
        raise HTTPException(404, "原加急记录不存在")
    package = None
    if kind == "package":
        
        package = db.get(Package, row.package_id, with_for_update=lock, populate_existing=lock)
        if package is None:
            raise HTTPException(404, "原收货记录不存在")
    if lock:
        row = db.query(model).filter(model.id == source_id).populate_existing().with_for_update().one()
    return _describe(kind, row, package)


def _assignment(db, kind, source_id, *, lock=False):
    query = db.query(Assignment).filter(Assignment.source_kind == kind, Assignment.source_id == source_id)
    return (query.populate_existing().with_for_update() if lock else query).one_or_none()


def summary(row):
    return {"version": row.version if row else 0,
            "assignee_id": row.assignee_id if row else None,
            "assignee_name": row.assignee_name if row else None,
            "status": "unassigned" if not row or row.assignee_id is None else "accepted" if row.accepted_at else "pending",
            "assigned_by_name": row.assigned_by_name if row else None,
            "assigned_at": row.assigned_at.isoformat() if row and row.assigned_at else None,
            "accepted_at": row.accepted_at.isoformat() if row and row.accepted_at else None,
            "notification_state": row.notification_state if row else None}


def summaries(db, kind, ids):
    rows = db.query(Assignment).filter(Assignment.source_kind == kind, Assignment.source_id.in_(list(ids))).all() if ids else []
    found = {r.source_id: summary(r) for r in rows}
    return {source_id: found.get(source_id, summary(None)) for source_id in ids}


def _permissions(db, source, row, user, manager=None):
    own = row is not None and row.assignee_id == user.id
    may_assign = own or source["marked_by"] == user.id
    if not may_assign:
        may_assign = can_manage(db, user) if manager is None else manager
    return {"can_assign": source["active"] and bool(may_assign),
            "can_accept": source["active"] and own and not row.accepted_at}


def context(db, kind, source_id, user):
    source = source_context(db, kind, source_id)
    row = _assignment(db, kind, source_id)
    history = []
    events = db.query(Event).filter(Event.assignment_id == row.id).order_by(Event.id.desc()).limit(31).all() if row else []
    for event in events[:30]:
        history.append({"id": event.id, "action": event.action, "actor_name": event.actor_name,
                        "at": event.recorded_at.isoformat(), "before": event.before_json, "after": event.after_json})
    return {"source": source, "assignment": summary(row), "current_user_id": user.id, **_permissions(db, source, row, user),
            "history": history, "history_truncated": len(events) > 30}


def _payload_hash(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def request_receipt(db, request_id, user, *, payload=None):
    event = db.query(Event).filter(Event.request_id == str(request_id)).one_or_none()
    if event is None:
        return None
    if event.actor_id != user.id:
        raise HTTPException(403, "只能核对本人提交的请求")
    if payload is not None and event.payload_sha256 != _payload_hash(payload):
        raise HTTPException(409, "同一请求编号的内容发生变化，请先核对原结果")
    if event.receipt_json is None:
        raise HTTPException(409, "原请求结果尚未确认，请稍后核对")
    return event.receipt_json


def run_request(db, request_id, payload, user, action, producer):
    """See the collaboration README for environment and data scope."""
    if request_id is None:
        request_id = uuid4()
    old = request_receipt(db, request_id, user, payload=payload)
    if old is not None:
        return old, True
    uid, name = _who(user)
    try:
        with db.begin_nested():
            event = Event(request_id=str(request_id), payload_sha256=_payload_hash(payload), action=action,
                          actor_id=uid, actor_name=name, payload_json=payload)
            db.add(event)
            db.flush()
            result = jsonable_encoder(producer(event))
            event.receipt_json = result
            db.flush()
        return result, False
    except IntegrityError:
        old = request_receipt(db, request_id, user, payload=payload)
        if old is None:
            raise
        return old, True


def initialize(db, kind, source_id, owner_id, user, *, parent_request=None):
    """只用于刚创建的来源；已有加急编辑时不调用，不覆盖已接手或已转交的人。"""
    source = source_context(db, kind, source_id, lock=True)
    if not source["active"]:
        raise HTTPException(409, "这条加急已取消或结束，请刷新查看原记录")
    row = _assignment(db, kind, source_id, lock=True)
    if row is not None:
        return row, None
    owner = eligible_user(db, owner_id) if owner_id is not None else None
    uid, name = _who(user)
    now = datetime.now()
    row = Assignment(source_kind=kind, source_id=source_id, assignee_id=owner.id if owner else None,
                     assignee_name=_who(owner)[1] if owner else None, assigned_by=uid,
                     assigned_by_name=name, assigned_at=now if owner else None, version=1,
                     created_at=now, updated_at=now)
    db.add(row)
    db.flush()
    from .assignment_notify import create_message
    message_id = create_message(db, row, source, user)
    request_id = uuid5(UUID(str(parent_request)), f"{kind}:{source_id}") if parent_request else uuid4()
    payload = {"kind": kind, "source_id": source_id, "owner_id": owner_id}
    result = summary(row)
    db.add(Event(request_id=str(request_id), payload_sha256=_payload_hash(payload), assignment_id=row.id,
                 source_kind=kind, source_id=source_id, action="created", actor_id=uid,
                 actor_name=name, payload_json=payload, after_json=result, receipt_json=result))
    db.flush()
    from .progress_service import safe_capture
    safe_capture(db, "initialize", kind, source_id)
    return row, message_id


def mutate(db, kind, source_id, req, user):
    payload = {"kind": kind, "source_id": source_id, **req.model_dump(mode="json", exclude={"request_id"})}
    message_ids = []

    def perform(event):
        source = source_context(db, kind, source_id, lock=True)
        if not source["active"]:
            raise HTTPException(409, "这条加急已取消或结束，请刷新查看原记录")
        row = _assignment(db, kind, source_id, lock=True)
        before = summary(row)
        if before["version"] != req.version:
            raise HTTPException(409, "负责人或接手状态已更新，请刷新后核对")
        permissions = _permissions(db, source, row, user)
        if req.action == "accept":
            if row is None or row.assignee_id != user.id:
                raise HTTPException(403, "只有当前负责人本人可以接手")
            eligible_user(db, user.id)
            if row.accepted_at is not None:
                raise HTTPException(409, "本人已接手，请刷新查看")
            row.accepted_at = datetime.now()
        else:
            if not permissions["can_assign"]:
                raise HTTPException(403, "只有本条负责人、设置人或云仓管理人员可以安排或转交")
            owner = eligible_user(db, req.assignee_id)
            if row is not None and row.assignee_id == owner.id:
                raise HTTPException(400, "请选择另一位负责人")
            if row is None:
                row = Assignment(source_kind=kind, source_id=source_id, version=0)
                db.add(row)
            row.assignee_id, row.assignee_name = _who(owner)
            row.assigned_by, row.assigned_by_name = _who(user)
            row.assigned_at = datetime.now()
            row.accepted_at = None
        row.version += 1
        row.updated_at = datetime.now()
        db.flush()
        if req.action == "assign":
            from .assignment_notify import create_message
            message_id = create_message(db, row, source, user)
            if message_id:
                message_ids.append((message_id, row.id))
        after = summary(row)
        event.assignment_id, event.source_kind, event.source_id = row.id, kind, source_id
        event.before_json, event.after_json = before, after
        return {"source": source, "assignment": after}

    result, replayed = run_request(db, req.request_id, payload, user, req.action, perform)
    return {**result, "replayed": replayed}, message_ids


def people(db, q="", offset=0):
    from auth.models import User

    query = _users_with_menu(db, "warehouse_qc")
    if q.strip():
        term = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(User.full_name.ilike(term, escape="\\"), User.username.ilike(term, escape="\\")))
    rows = query.order_by(User.full_name, User.id).offset(offset).limit(51).all()
    ids = [row.id for row in rows[:50]]
    po_active = select(PoFlag.id).where(_active_clause("po")).correlate(None)
    box_active = select(BoxFlag.id).join(Package, Package.id == BoxFlag.package_id).where(_active_clause("package")).correlate(None)
    counts = db.query(Assignment.assignee_id,
        func.sum(case((Assignment.accepted_at.is_(None), 1), else_=0)),
        func.sum(case((Assignment.accepted_at.isnot(None), 1), else_=0))).filter(
            Assignment.assignee_id.in_(ids), or_(
                and_(Assignment.source_kind == "po", Assignment.source_id.in_(po_active)),
                and_(Assignment.source_kind == "package", Assignment.source_id.in_(box_active)))).group_by(Assignment.assignee_id).all() if ids else []
    workloads = {uid: (int(pending), int(accepted)) for uid, pending, accepted in counts}
    return {"rows": [{"id": row.id, "name": _who(row)[1], "username": row.username,
                       "pending": workloads.get(row.id, (0, 0))[0], "accepted": workloads.get(row.id, (0, 0))[1]}
                      for row in rows[:50]], "has_more": len(rows) > 50}


def list_work(db, user, view="assigned", offset=0):
    manager = can_manage(db, user)
    if view == "all" and not manager:
        raise HTTPException(403, "只有云仓管理人员可以查看全部加急分工")
    queries = []
    for kind, model in (("po", PoFlag), ("package", BoxFlag)):
        query = select(literal(kind).label("kind"), model.id.label("source_id"), model.marked_at.label("marked_at")).outerjoin(
            Assignment, and_(Assignment.source_kind == kind, Assignment.source_id == model.id))
        if kind == "package":
            query = query.join(Package, Package.id == model.package_id)
        query = query.where(_active_clause(kind))
        if view == "assigned":
            query = query.where(Assignment.assignee_id == user.id)
        elif view == "created":
            query = query.where(model.marked_by == user.id)
        queries.append(query)
    combined = union_all(*queries).subquery()
    keys = db.execute(select(combined).order_by(combined.c.marked_at.desc(), combined.c.kind, combined.c.source_id.desc()).offset(offset).limit(51)).mappings().all()
    keys, has_more = keys[:50], len(keys) > 50
    sources, assignment_rows = {}, {}
    for kind, model in (("po", PoFlag), ("package", BoxFlag)):
        ids = [k["source_id"] for k in keys if k["kind"] == kind]
        if not ids:
            continue
        if kind == "po":
            for row in db.query(model).filter(model.id.in_(ids)):
                sources[(kind, row.id)] = _describe(kind, row)
        else:
            for row, pkg in db.query(model, Package).join(Package, Package.id == model.package_id).filter(model.id.in_(ids)):
                sources[(kind, row.id)] = _describe(kind, row, pkg)
        for row in db.query(Assignment).filter(Assignment.source_kind == kind, Assignment.source_id.in_(ids)):
            assignment_rows[(kind, row.source_id)] = row
    result = []
    for key in keys:
        pair = (key["kind"], key["source_id"])
        source, row = sources[pair], assignment_rows.get(pair)
        result.append({"source": source, "assignment": summary(row), **_permissions(db, source, row, user, manager)})
    return {"rows": result, "has_more": has_more, "can_manage": manager, "current_user_id": user.id}
