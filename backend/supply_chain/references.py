"""Approved sourcing references: explicit recipients, read access only."""
from fastapi import HTTPException
from messages.models import Message
from supply_chain import access as acl, service as svc
from supply_chain.models import Event, Task

ACTION = "forward_reference"


def received_query(user, db):
    if not acl.sourcing(user, db):
        return db.query(Task).filter(False)
    grant = db.query(Event.id).filter(
        Event.task_id == Task.id, Event.action == ACTION,
        Event.snapshot["recipient_id"].as_integer() == user.id,
        Event.snapshot["version"].as_integer() == Task.version,
    ).exists()
    return db.query(Task).filter(Task.status == "approved", Task.workflow_version != 3, grant)


def readable_task(tid, user, db):
    task = acl.query(user, db).filter(Task.id == tid).first()
    if task is not None:
        return task, False
    task = received_query(user, db).filter(Task.id == tid).first()
    if task is None:
        raise HTTPException(404, "任务不存在或无权访问")
    return task, True


def can_forward(task, user, db):
    return task.status == "approved" and task.workflow_version != 3 and acl.manager(user, db)


def forward(db, task, user, body):
    if not can_forward(task, user, db):
        raise HTTPException(403, "仅主管可转发已通过的寻源资料")
    recipients = [acl.valid_assignee(uid, db) for uid in dict.fromkeys(body.recipient_ids)]
    
    
    existing = {e.snapshot.get("recipient_id") for e in db.query(Event).filter_by(
        task_id=task.id, action=ACTION) if e.snapshot.get("version") == task.version}
    added = [person for person in recipients if person.id not in existing]
    for person in added:
        svc.audit(db, task, user, ACTION, body.note,
                  recipient_id=person.id, recipient_name=svc.name(person))
    if added:
        db.add(Message(title=f"SKU 参考：{task.sku}"[:200],
            content=f"{svc.name(user)} 转发了已通过的产品资料：{task.sku} {task.product_name}。\n"
                    "请进入供应链管理 → 收到的参考，查看并复制需求与供应商资料。"
                    + (f"\n备注：{body.note}" if body.note else ""),
            recipient_type="user", recipient_ids=[p.id for p in added],
            popup=False, push_feishu=False, is_active=True, sender_id=user.id))
    return {"recipients": [{"id": p.id, "name": svc.name(p)} for p in recipients],
            "forwarded": len(added), "already_forwarded": len(recipients) - len(added)}


def asset_ids(task, db):
    from supply_chain.models import Candidate
    candidate = db.query(Candidate).filter_by(task_id=task.id, id=task.selected_candidate_id).first()
    data = candidate.data if candidate else {}
    return {task.image_asset_id, *data.get("photo_asset_ids", []), *data.get("evidence_asset_ids", [])} - {None}


def reference_data(task, user, db, *, detail=False):
    data = svc.task_data(task, user, db, detail=detail, read_only=True)
    data["is_reference"] = True
    if detail:
        data["candidates"] = [c for c in data["candidates"] if c["id"] == task.selected_candidate_id]
        allowed = asset_ids(task, db)
        data["assets"] = [a for a in data["assets"] if a["id"] in allowed]
        data.update(events=[], archive=None, registration=None, review_notification=None,
                    procurement_children=[], procurement_parent_id=None)
    return data
