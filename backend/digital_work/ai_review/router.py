from copy import deepcopy
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from .catalog import CATALOG, OWNER_NAMES, ROLES, STEPS, initial_documents
from .models import Record, Scenario
from .schemas import ConfirmStep, EditStep

router = APIRouter(prefix="/ai-scenarios", tags=["AI场景五步确认"])
access = require_menu("digital_work")


def records(db, code):
    return db.query(Record).filter(Record.scenario_code == code).order_by(Record.id).all()


def actor_roles(row, uid):
    return [role for role, members in row.members.items() if any(p["id"] == uid for p in members)]


def get_row(db, code, user, lock=False):
    query = db.query(Scenario).filter(Scenario.code == code)
    row = (query.with_for_update() if lock else query).first()
    if row is None or (not is_admin(user) and not actor_roles(row, user.id)):
        raise HTTPException(404, "场景尚未建立或无权访问")
    return row


def step_definition(step):
    if not 1 <= step <= 5:
        raise HTTPException(422, "步骤必须为1至5")
    return STEPS[step - 1]


def progress(row, history):
    steps = []
    prior = True
    for definition, document in zip(STEPS, row.documents):
        latest = {}
        for item in history:
            if item.kind == "decision" and item.step == definition["id"] and item.revision == document["revision"]:
                latest[(item.role, item.actor_id)] = item
        required = []
        for role in definition["roles"]:
            for person in row.members[role]:
                item = latest.get((role, person["id"]))
                required.append({**person, "role": role, "role_label": ROLES[role],
                    "outcome": item.outcome if item else "pending", "note": item.note if item else "",
                    "confirmed_at": item.created_at.isoformat() if item else None})
        complete = bool(required) and all(item["outcome"] == "approved" for item in required)
        steps.append({**definition, **document, "required": required, "unlocked": prior,
                      "complete": complete and prior})
        prior = prior and complete
    return steps


def result(row, user, db):
    steps = progress(row, records(db, row.code))
    return {"code": row.code, **CATALOG[row.code], "version": row.version,
            "steps": steps, "members": row.members, "my_roles": actor_roles(row, user.id),
            "can_edit": is_admin(user) or bool(actor_roles(row, user.id)),
            "completed_steps": sum(s["complete"] for s in steps), "auto_publish_enabled": False}


def locked_write(db, code, user, version):
    row = get_row(db, code, user, lock=True)
    if row.version != version:
        raise HTTPException(409, "已有其他人更新，请刷新后重新核对；本次未保存")
    return row


@router.get("")
def listing(db: Session = Depends(get_db), user=Depends(access)):
    initialized = {row.code: row for row in db.query(Scenario).filter(Scenario.code.in_(CATALOG)).all()}
    items = []
    for code, template in CATALOG.items():
        row = initialized.get(code)
        if row and (is_admin(user) or actor_roles(row, user.id)):
            items.append(result(row, user, db))
        elif not row and is_admin(user):
            items.append({"code": code, **template, "version": None, "steps": [], "completed_steps": 0})
    return {"items": items, "can_initialize": is_admin(user), "user_id": user.id,
            "user_name": user.full_name or user.username}


@router.post("/{code}/initialize")
def initialize(code: str, db: Session = Depends(get_db), user=Depends(access)):
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可建立场景并绑定Owner身份")
    if code not in CATALOG:
        raise HTTPException(404, "未知场景")
    existing = db.query(Scenario).filter(Scenario.code == code).first()
    if existing:
        return result(existing, user, db)
    members = {}
    for role, names in CATALOG[code].get("owner_names", OWNER_NAMES).items():
        members[role] = []
        for name in names:
            people = db.query(User).filter(User.full_name == name, User.is_active.is_(True)).all()
            if len(people) != 1:
                raise HTTPException(422, f"{name}未唯一匹配在职账号，请先核对人员档案；未建立场景")
            members[role].append({"id": people[0].id, "name": name})
    row = Scenario(code=code, version=1, documents=initial_documents(code), members=members, created_by=user.id)
    db.add(row)
    db.add(Record(scenario_code=code, step=0, revision=1, kind="initialize", actor_id=user.id,
                  actor_name=user.full_name or user.username, role="", outcome="created",
                  note="建立五步确认草案并绑定指定Owner；未启用AI评论", snapshot={"members": members, "documents": row.documents}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "场景已由其他人建立，请刷新")
    return result(row, user, db)


@router.put("/{code}/steps/{step}")
def edit(code: str, step: int, body: EditStep, db: Session = Depends(get_db), user=Depends(access)):
    definition = step_definition(step)
    if set(body.answers) != {key for key, _ in definition["fields"]}:
        raise HTTPException(422, "字段不符合当前步骤")
    row = locked_write(db, code, user, body.version)
    if row.documents[step - 1]["answers"] == body.answers:
        return result(row, user, db)
    documents = deepcopy(row.documents)
    before = deepcopy(documents[step - 1])
    documents[step - 1]["answers"] = body.answers
    for document in documents[step - 1:]:
        document["revision"] += 1
    row.documents = documents
    row.version += 1
    row.updated_at = datetime.now(timezone.utc)
    db.add(Record(scenario_code=code, step=step, revision=documents[step - 1]["revision"], kind="edit",
                  actor_id=user.id, actor_name=user.full_name or user.username, role="", outcome="revised",
                  note="更新本步文档；本步及后续步骤的旧确认失效", snapshot={"before": before, "after": documents[step - 1]}))
    db.commit()
    return result(row, user, db)


@router.post("/{code}/steps/{step}/decisions")
def decide(code: str, step: int, body: ConfirmStep, db: Session = Depends(get_db), user=Depends(access)):
    definition = step_definition(step)
    row = locked_write(db, code, user, body.version)
    if body.role not in definition["roles"] or body.role not in actor_roles(row, user.id):
        raise HTTPException(403, "只能以本人承担的角色确认，管理员不能代签")
    state = progress(row, records(db, code))[step - 1]
    if not state["unlocked"]:
        raise HTTPException(409, "前置步骤尚未全部通过，请先完成前一步")
    if body.outcome == "approved" and any(not value.strip() for value in state["answers"].values()):
        raise HTTPException(422, "请先补齐当前步骤全部资料；暂不具备条件可记录保留意见或退回")
    row.version += 1
    row.updated_at = datetime.now(timezone.utc)
    db.add(Record(scenario_code=code, step=step, revision=state["revision"], kind="decision", actor_id=user.id,
                  actor_name=user.full_name or user.username, role=body.role, outcome=body.outcome,
                  note=body.note, snapshot={"answers": deepcopy(state["answers"]), "members": deepcopy(row.members)}))
    
    if body.outcome != "approved":
        documents = deepcopy(row.documents)
        for document in documents[step:]:
            document["revision"] += 1
        row.documents = documents
    db.commit()
    return result(row, user, db)


@router.get("/{code}/history")
def history(code: str, db: Session = Depends(get_db), user=Depends(access)):
    get_row(db, code, user)
    rows = db.query(Record).filter(Record.scenario_code == code).order_by(Record.id.desc()).limit(100).all()
    return [{"id": r.id, "step": r.step, "revision": r.revision, "kind": r.kind, "actor_name": r.actor_name,
             "role": r.role, "outcome": r.outcome, "note": r.note, "snapshot": r.snapshot,
             "created_at": r.created_at.isoformat()} for r in rows]


@router.get("/{code}/steps/{step}/document")
def document(code: str, step: int, db: Session = Depends(get_db), user=Depends(access)):
    step_definition(step)
    row = get_row(db, code, user)
    state = progress(row, records(db, code))[step - 1]
    lines = [f"# {CATALOG[code]['title']} · 第{step}步 {state['title']}", "",
             f"文档版本：{state['revision']}；导出时间：{datetime.now(timezone.utc).isoformat()}", "",
             "当前状态：" + ("本步骤全部通过" if state["complete"] else "未全部通过"), "",
             "本页仅记录场景确认，不启用AI评论、不代替正式审批或部署授权。", ""]
    for key, label in state["fields"]:
        lines.extend([f"## {label}", "", state["answers"][key] or "未填写", ""])
    lines.extend(["## 当前版本确认记录", ""])
    for item in state["required"]:
        label = {"approved": "通过", "conditional": "有条件/待补充", "returned": "退回修改", "pending": "待确认"}[item["outcome"]]
        lines.extend([f"- {item['name']} / {item['role_label']}：{label}；{item['confirmed_at'] or '尚未确认'}", item["note"], ""])
    return Response("\n".join(lines), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{code}-step-{step}-v{state["revision"]}.md"'})
