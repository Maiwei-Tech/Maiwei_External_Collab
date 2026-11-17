"""Approval platform API."""
import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from approval import constants as C
from approval.engine import add_sign_task, approve_task, reject_task, start_instance, transfer_task
from approval.models import (
    ApprovalComment,
    ApprovalGroup,
    ApprovalInstance,
    ApprovalNodeRun,
    ApprovalTask,
    ApprovalTemplate,
    ApprovalTemplateDraft,
    ApprovalTemplateVersion,
)
from approval.permissions import can_act_task, can_launch_template, can_manage_template, can_view_instance, visible_node_runs_for_user
from approval.schemas import AddSignIn, CommentIn, DraftIn, GroupIn, InstanceCreateIn, RejectIn, TaskActionIn, TemplateCreateIn, TransferIn
from approval.template_validation import TemplateValidationError, validate_template_config
from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu

router = APIRouter(prefix="/api/approval", tags=["审批中心"])
from approval.intelligence_router import router as intelligence_router
router.include_router(intelligence_router)
_dep = require_menu("approval")
_UPLOAD_DIR = Path(__file__).resolve().parent.parent / "static" / "approval"
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
_MAX_UPLOAD = 30 * 1024 * 1024


@router.get("/health")
def approval_health(_: User = Depends(_dep)):
    return {"ok": True}


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _hash_snapshot(snapshot: dict) -> str:
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _name_map(db: Session, uids: Iterable[int]) -> Dict[int, str]:
    ids = {uid for uid in uids if uid}
    if not ids:
        return {}
    rows = db.query(User.id, User.full_name, User.username).filter(User.id.in_(ids)).all()
    return {uid: (full_name or username or f"#{uid}") for uid, full_name, username in rows}


def _template_summary(t: ApprovalTemplate) -> dict:
    return {
        "id": t.id,
        "groupId": t.group_id,
        "name": t.name,
        "icon": t.icon,
        "description": t.description,
        "status": t.status,
        "latestVersionId": t.latest_version_id,
        "createdAt": _iso(t.created_at),
        "updatedAt": _iso(t.updated_at),
    }


def _draft_payload(draft: ApprovalTemplateDraft | None) -> dict:
    if not draft:
        return {"baseConfig": {}, "formSchema": {"fields": []}, "flowSchema": {"nodes": []}, "settings": {}}
    return {
        "baseConfig": draft.base_config or {},
        "formSchema": draft.form_schema or {"fields": []},
        "flowSchema": draft.flow_schema or {"nodes": []},
        "settings": draft.settings or {},
        "updatedAt": _iso(draft.updated_at),
    }


def _instance_summary(o: ApprovalInstance, names: Dict[int, str]) -> dict:
    return {
        "id": o.id,
        "code": o.code,
        "title": o.title,
        "summary": o.summary,
        "status": o.status,
        "templateId": o.template_id,
        "initiator": names.get(o.initiator_uid, ""),
        "createdAt": _iso(o.created_at),
        "updatedAt": _iso(o.updated_at),
        "completedAt": _iso(o.completed_at),
        "currentState": o.current_state or {},
    }


def _task_payload(task: ApprovalTask, names: Dict[int, str]) -> dict:
    return {
        "id": task.id,
        "nodeRunId": task.node_run_id,
        "type": task.task_type,
        "assigneeUid": task.assignee_uid,
        "assignee": names.get(task.assignee_uid, ""),
        "status": task.status,
        "isCurrent": bool(task.is_current),
        "action": task.action,
        "opinion": task.opinion,
        "attachments": task.attachments or [],
        "assignedAt": _iso(task.assigned_at),
        "actedAt": _iso(task.acted_at),
    }


def _related_instance_ids(db: Session, user: User) -> list[int]:
    task_ids = [
        iid
        for (iid,) in db.query(ApprovalTask.instance_id)
        .filter(ApprovalTask.assignee_uid == user.id)
        .distinct()
        .all()
    ]
    owned_ids = [
        iid
        for (iid,) in db.query(ApprovalInstance.id)
        .filter(or_(ApprovalInstance.initiator_uid == user.id, ApprovalInstance.on_behalf_of_uid == user.id))
        .all()
    ]
    return sorted(set(task_ids + owned_ids))


@router.get("/groups")
def list_groups(db: Session = Depends(get_db), _: User = Depends(_dep)):
    rows = db.query(ApprovalGroup).order_by(ApprovalGroup.sort_order, ApprovalGroup.id).all()
    return {"items": [
        {"id": g.id, "name": g.name, "sortOrder": g.sort_order, "isActive": g.is_active}
        for g in rows
    ]}


@router.post("/groups")
def create_group(body: GroupIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    if not is_admin(user):
        raise HTTPException(403, "只有管理员可新建审批分组")
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "分组名称不能为空")
    g = ApprovalGroup(name=name, sort_order=body.sortOrder, is_active=body.isActive)
    db.add(g)
    db.commit()
    return {"id": g.id}


@router.patch("/groups/{gid}")
def update_group(gid: int, body: GroupIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    if not is_admin(user):
        raise HTTPException(403, "只有管理员可编辑审批分组")
    g = db.get(ApprovalGroup, gid)
    if not g:
        raise HTTPException(404, "审批分组不存在")
    g.name = body.name.strip()
    g.sort_order = body.sortOrder
    g.is_active = body.isActive
    db.commit()
    return {"ok": True}


@router.get("/templates")
def list_templates(
    status: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    q = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.admins))
    if status.strip():
        q = q.filter(ApprovalTemplate.status == status.strip())
    rows = q.order_by(ApprovalTemplate.id.desc()).all()
    if not is_admin(user):
        rows = [t for t in rows if can_manage_template(user, t, db)]
    return {"items": [_template_summary(t) for t in rows]}


@router.post("/templates")
def create_template(body: TemplateCreateIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    if not is_admin(user):
        raise HTTPException(403, "只有管理员可创建审批模板")
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "审批名称不能为空")
    t = ApprovalTemplate(
        group_id=body.groupId,
        name=name,
        icon=body.icon.strip() or None,
        description=body.description.strip() or None,
        status=C.TEMPLATE_DRAFT,
        created_by=user.id,
    )
    db.add(t)
    db.flush()
    db.add(ApprovalTemplateDraft(
        template_id=t.id,
        base_config={"name": name, "icon": t.icon, "description": t.description, "groupId": t.group_id},
        form_schema={"fields": []},
        flow_schema={"nodes": []},
        settings={},
        updated_by=user.id,
    ))
    db.commit()
    return {"id": t.id}


@router.get("/templates/{tid}")
def get_template(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = (
        db.query(ApprovalTemplate)
        .options(selectinload(ApprovalTemplate.draft), selectinload(ApprovalTemplate.admins), selectinload(ApprovalTemplate.permissions))
        .filter(ApprovalTemplate.id == tid)
        .first()
    )
    if not t:
        raise HTTPException(404, "审批模板不存在")
    if not can_manage_template(user, t, db):
        raise HTTPException(403, "无权管理该审批模板")
    data = _template_summary(t)
    data["draft"] = _draft_payload(t.draft)
    return data


@router.patch("/templates/{tid}/draft")
def save_draft(tid: int, body: DraftIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.admins), selectinload(ApprovalTemplate.draft)).filter(ApprovalTemplate.id == tid).first()
    if not t:
        raise HTTPException(404, "审批模板不存在")
    if not can_manage_template(user, t, db):
        raise HTTPException(403, "无权编辑该审批模板")
    if not t.draft:
        t.draft = ApprovalTemplateDraft(template_id=t.id)
    t.draft.base_config = body.baseConfig
    t.draft.form_schema = body.formSchema
    t.draft.flow_schema = body.flowSchema
    t.draft.settings = body.settings
    t.draft.updated_by = user.id
    t.name = (body.baseConfig or {}).get("name") or t.name
    t.icon = (body.baseConfig or {}).get("icon") or t.icon
    t.description = (body.baseConfig or {}).get("description") or t.description
    db.commit()
    return {"ok": True}


@router.post("/templates/{tid}/publish")
def publish_template(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.admins), selectinload(ApprovalTemplate.draft)).filter(ApprovalTemplate.id == tid).first()
    if not t or not t.draft:
        raise HTTPException(404, "审批模板草稿不存在")
    if not can_manage_template(user, t, db):
        raise HTTPException(403, "无权发布该审批模板")
    try:
        validate_template_config(t.draft.base_config, t.draft.form_schema, t.draft.flow_schema, t.draft.settings)
    except TemplateValidationError as exc:
        raise HTTPException(422, str(exc))
    snapshot = {
        "base_config": t.draft.base_config or {},
        "form_schema": t.draft.form_schema or {},
        "flow_schema": t.draft.flow_schema or {},
        "settings": t.draft.settings or {},
    }
    latest_no = max([v.version_no for v in (t.versions or [])] or [0])
    v = ApprovalTemplateVersion(
        template_id=t.id,
        version_no=latest_no + 1,
        snapshot=snapshot,
        snapshot_hash=_hash_snapshot(snapshot),
        published_by=user.id,
        is_active=True,
    )
    db.add(v)
    db.flush()
    t.latest_version_id = v.id
    t.status = C.TEMPLATE_PUBLISHED
    db.commit()
    return {"id": v.id, "versionNo": v.version_no}


@router.post("/templates/{tid}/copy")
def copy_template(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.draft)).filter(ApprovalTemplate.id == tid).first()
    if not t:
        raise HTTPException(404, "审批模板不存在")
    if not is_admin(user):
        raise HTTPException(403, "只有管理员可复制审批模板")
    new_t = ApprovalTemplate(group_id=t.group_id, name=f"{t.name} 副本", icon=t.icon, description=t.description, status=C.TEMPLATE_DRAFT, created_by=user.id)
    db.add(new_t)
    db.flush()
    draft = t.draft
    db.add(ApprovalTemplateDraft(
        template_id=new_t.id,
        base_config={**((draft.base_config if draft else {}) or {}), "name": new_t.name},
        form_schema=(draft.form_schema if draft else {"fields": []}) or {"fields": []},
        flow_schema=(draft.flow_schema if draft else {"nodes": []}) or {"nodes": []},
        settings=(draft.settings if draft else {}) or {},
        updated_by=user.id,
    ))
    db.commit()
    return {"id": new_t.id}


@router.post("/templates/{tid}/disable")
def disable_template(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.admins)).filter(ApprovalTemplate.id == tid).first()
    if not t:
        raise HTTPException(404, "审批模板不存在")
    if not can_manage_template(user, t, db):
        raise HTTPException(403, "无权停用该审批模板")
    t.status = C.TEMPLATE_DISABLED
    db.commit()
    return {"ok": True}


@router.get("/templates/{tid}/versions")
def list_versions(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.admins), selectinload(ApprovalTemplate.versions)).filter(ApprovalTemplate.id == tid).first()
    if not t:
        raise HTTPException(404, "审批模板不存在")
    if not can_manage_template(user, t, db):
        raise HTTPException(403, "无权查看该审批模板版本")
    return {"items": [
        {"id": v.id, "versionNo": v.version_no, "snapshotHash": v.snapshot_hash, "publishedAt": _iso(v.published_at), "isActive": v.is_active}
        for v in t.versions
    ]}


@router.get("/launchable")
def launchable(db: Session = Depends(get_db), user: User = Depends(_dep)):
    rows = (
        db.query(ApprovalTemplate)
        .options(selectinload(ApprovalTemplate.permissions))
        .filter(ApprovalTemplate.status == C.TEMPLATE_PUBLISHED)
        .order_by(ApprovalTemplate.id.desc())
        .all()
    )
    rows = [t for t in rows if can_launch_template(user, t, db)]
    return {"items": [_template_summary(t) for t in rows]}


@router.get("/launchable/{tid}")
def get_launchable_template(tid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = (
        db.query(ApprovalTemplate)
        .options(selectinload(ApprovalTemplate.permissions))
        .filter(ApprovalTemplate.id == tid, ApprovalTemplate.status == C.TEMPLATE_PUBLISHED)
        .first()
    )
    if not t or not can_launch_template(user, t, db):
        raise HTTPException(404, "审批模板不存在或无权发起")
    version = db.get(ApprovalTemplateVersion, t.latest_version_id)
    if not version:
        raise HTTPException(404, "审批模板版本不存在")
    data = _template_summary(t)
    data["version"] = {
        "id": version.id,
        "versionNo": version.version_no,
        "snapshot": version.snapshot or {},
    }
    return data


@router.post("/instances")
def create_instance(body: InstanceCreateIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    t = db.query(ApprovalTemplate).options(selectinload(ApprovalTemplate.permissions)).filter(ApprovalTemplate.id == body.templateId).first()
    if not t or t.status != C.TEMPLATE_PUBLISHED:
        raise HTTPException(404, "审批模板不存在或未发布")
    if not can_launch_template(user, t, db):
        raise HTTPException(403, "无权发起该审批")
    version_id = body.versionId or t.latest_version_id
    version = db.get(ApprovalTemplateVersion, version_id)
    if not version or version.template_id != t.id:
        raise HTTPException(404, "审批模板版本不存在")
    instance = start_instance(db, version, user, body.formData, body.onBehalfOfUid)
    db.commit()
    return {"id": instance.id, "code": instance.code, "status": instance.status}


@router.get("/instances")
def list_instances(
    scope: str = Query("pending"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    q = db.query(ApprovalInstance).options(selectinload(ApprovalInstance.tasks), selectinload(ApprovalInstance.template).selectinload(ApprovalTemplate.admins))
    s = scope.strip().lower()
    if s == "pending":
        ids = [iid for (iid,) in db.query(ApprovalTask.instance_id).filter(ApprovalTask.assignee_uid == user.id, ApprovalTask.status == C.TASK_PENDING, ApprovalTask.is_current == True).all()]  # noqa: E712
        q = q.filter(ApprovalInstance.id.in_(ids or [-1]))
    elif s == "mine":
        q = q.filter(or_(ApprovalInstance.initiator_uid == user.id, ApprovalInstance.on_behalf_of_uid == user.id))
    elif s == "done":
        ids = [iid for (iid,) in db.query(ApprovalTask.instance_id).filter(ApprovalTask.assignee_uid == user.id, ApprovalTask.status != C.TASK_PENDING).all()]
        q = q.filter(ApprovalInstance.id.in_(ids or [-1]))
    elif s == "cc":
        ids = [iid for (iid,) in db.query(ApprovalTask.instance_id).filter(ApprovalTask.assignee_uid == user.id, ApprovalTask.task_type == C.NODE_CC).all()]
        q = q.filter(ApprovalInstance.id.in_(ids or [-1]))
    elif s == "all" and not is_admin(user):
        ids = _related_instance_ids(db, user)
        q = q.filter(ApprovalInstance.id.in_(ids or [-1]))
    elif s != "all":
        q = q.filter(or_(ApprovalInstance.initiator_uid == user.id, ApprovalInstance.on_behalf_of_uid == user.id))
    total = q.count()
    rows = q.order_by(ApprovalInstance.id.desc()).offset((page - 1) * pageSize).limit(pageSize).all()
    names = _name_map(db, [o.initiator_uid for o in rows])
    return {"items": [_instance_summary(o, names) for o in rows], "total": total, "page": page, "pageSize": pageSize}


@router.get("/instances/{iid}")
def get_instance(iid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = (
        db.query(ApprovalInstance)
        .options(
            selectinload(ApprovalInstance.node_runs),
            selectinload(ApprovalInstance.tasks),
            selectinload(ApprovalInstance.comments),
            selectinload(ApprovalInstance.template).selectinload(ApprovalTemplate.admins),
        )
        .filter(ApprovalInstance.id == iid)
        .first()
    )
    if not o:
        raise HTTPException(404, "审批实例不存在")
    if not can_view_instance(user, o, db):
        raise HTTPException(403, "无权查看该审批")
    uids = [o.initiator_uid, o.on_behalf_of_uid]
    uids += [t.assignee_uid for t in o.tasks]
    uids += [c.author_uid for c in o.comments]
    names = _name_map(db, uids)
    visible_nodes = visible_node_runs_for_user(user, o, db)
    current_tasks = [t for t in o.tasks if t.status == C.TASK_PENDING and t.is_current]
    return {
        **_instance_summary(o, names),
        "formData": o.form_data or {},
        "versionSnapshot": o.version_snapshot or {},
        "nodes": [
            {
                "id": n.id,
                "key": n.node_key,
                "name": n.node_name,
                "type": n.node_type,
                "status": n.status,
                "strategy": n.strategy,
                "startedAt": _iso(n.started_at),
                "completedAt": _iso(n.completed_at),
            }
            for n in visible_nodes
        ],
        "tasks": [_task_payload(t, names) for t in o.tasks],
        "currentTasks": [_task_payload(t, names) for t in current_tasks],
        "comments": [
            {"id": c.id, "author": names.get(c.author_uid, ""), "text": c.text, "attachments": c.attachments or [], "createdAt": _iso(c.created_at)}
            for c in o.comments
        ],
        "canActTaskIds": [t.id for t in current_tasks if can_act_task(user, t)],
    }


def _get_task_for_action(db: Session, tid: int, user: User) -> ApprovalTask:
    task = (
        db.query(ApprovalTask)
        .options(selectinload(ApprovalTask.instance), selectinload(ApprovalTask.node_run).selectinload(ApprovalNodeRun.tasks))
        .filter(ApprovalTask.id == tid)
        .first()
    )
    if not task:
        raise HTTPException(404, "审批任务不存在")
    if not can_act_task(user, task):
        raise HTTPException(403, "无权处理该审批任务")
    return task


@router.post("/tasks/{tid}/approve")
def approve(tid: int, body: TaskActionIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    task = _get_task_for_action(db, tid, user)
    approve_task(db, task, actor_uid=user.id, opinion=body.opinion, attachments=body.attachments)
    db.commit()
    return {"ok": True, "status": task.instance.status}


@router.post("/tasks/{tid}/reject")
def reject(tid: int, body: RejectIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    task = _get_task_for_action(db, tid, user)
    reject_task(db, task, actor_uid=user.id, opinion=body.opinion, attachments=body.attachments, target_node_key=body.targetNodeKey)
    db.commit()
    return {"ok": True, "status": task.instance.status}


@router.post("/tasks/{tid}/transfer")
def transfer(tid: int, body: TransferIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    task = _get_task_for_action(db, tid, user)
    new_task = transfer_task(db, task, actor_uid=user.id, target_uid=body.targetUid, opinion=body.opinion)
    db.commit()
    return {"ok": True, "taskId": new_task.id}


@router.post("/tasks/{tid}/add-sign")
def add_sign(tid: int, body: AddSignIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    task = _get_task_for_action(db, tid, user)
    tasks = add_sign_task(db, task, actor_uid=user.id, target_uids=body.targetUids, mode=body.mode)
    db.commit()
    return {"ok": True, "taskIds": [t.id for t in tasks]}


@router.post("/instances/{iid}/comments")
def add_comment(iid: int, body: CommentIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = db.query(ApprovalInstance).options(selectinload(ApprovalInstance.tasks), selectinload(ApprovalInstance.template).selectinload(ApprovalTemplate.admins)).filter(ApprovalInstance.id == iid).first()
    if not o:
        raise HTTPException(404, "审批实例不存在")
    if not can_view_instance(user, o, db):
        raise HTTPException(403, "无权评论该审批")
    if not (body.text.strip() or body.attachments):
        raise HTTPException(400, "评论不能为空")
    c = ApprovalComment(instance_id=iid, author_uid=user.id, text=body.text.strip() or None, attachments=body.attachments or None)
    db.add(c)
    db.commit()
    return {"ok": True, "id": c.id}


@router.post("/upload")
async def upload(file: UploadFile = File(...), _: User = Depends(_dep)):
    raw = await file.read()
    if len(raw) > _MAX_UPLOAD:
        raise HTTPException(413, "文件过大(>30MB)")
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", file.filename or "file")[-80:]
    fname = f"{int(time.time() * 1000)}_{safe}"
    (_UPLOAD_DIR / fname).write_bytes(raw)
    return {"name": file.filename, "url": f"/static/approval/{fname}", "size": len(raw)}
