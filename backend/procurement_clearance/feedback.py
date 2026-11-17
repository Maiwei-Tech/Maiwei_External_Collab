"""Assignment feedback and owner-reviewed corrections; no ERP or Feishu writes."""
import copy
import uuid
from sqlalchemy import select

from auth.models import User
from procurement_clearance import records, workflow as w
from procurement_clearance.models import ClearanceAssignment as Assignment


def visible(payload, row_ids):
    allowed = set(row_ids)
    return [f for f in payload.get("assignmentFeedback", []) if set(f["rowIds"]) & allowed]


def report(uid, task_id, version, row_ids, reason, suggestion):
    reason, suggestion = reason.strip(), suggestion.strip()
    if not reason:
        w.fail("请填写分配有误的原因", 422)
    with records.SessionLocal() as db:
        task = db.get(Assignment, task_id)
        if task is None or task.user_id != uid:
            w.fail("任务不存在或未分配给当前账号", 404)
        review = w.lock(db, task.owner_id, task.conversion_id, task.file_key)
        task = db.execute(select(Assignment).where(Assignment.id == task_id).execution_options(populate_existing=True)).scalar_one_or_none()
        if task is None:
            w.fail("任务已撤回或调整，请刷新待办", 404)
        if review.status != "assigned" or task.version != version:
            w.fail("任务已更新，请重新载入后反馈")
        if task.status == "submitted":
            w.fail("方案已提交，请先联系采购退回后反馈")
        allowed = {r["rowId"]: r for r in w.scoped_rows(task, review.payload)}
        selected = set(row_ids)
        if not selected or selected - allowed.keys():
            w.fail("只能反馈分配给自己的明细", 403)
        existing = visible(review.payload, selected)
        if any(f["status"] == "open" for f in existing):
            w.fail("所选明细已有待处理反馈，请勿重复提交")
        person = db.get(User, uid)
        payload = copy.deepcopy(review.payload)
        payload.setdefault("assignmentFeedback", []).append({
            "id": str(uuid.uuid4()), "taskId": task_id, "reporterId": uid,
            "reporter": person.full_name, "rowIds": sorted(selected),
            "skus": [allowed[r]["SKU"] for r in sorted(selected)],
            "reason": reason, "suggestion": suggestion, "status": "open",
            "createdAt": records.now().isoformat(), "resolution": "", "resolvedAt": ""})
        for peer in w.tasks(db, task.conversion_id, task.file_key):
            if peer.group_name == task.group_name:
                peer.version += 1
                peer.updated_at = records.now()
        w.audit(payload, uid, f"反馈分配有误：{len(selected)}条，{reason}")
        w.touch(review, payload)
        db.commit()
    return w.task_detail(uid, task_id)


def resolve(uid, run_id, key, version, feedback_id, action, target_id, note):
    if not note.strip():
        w.fail("请填写处理说明", 422)
    with records.SessionLocal() as db:
        review = w.lock(db, uid, run_id, key, version)
        if review.status != "assigned":
            w.fail("文件已撤回，请在重新分配后处理反馈")
        payload = copy.deepcopy(review.payload)
        item = next((f for f in payload.get("assignmentFeedback", []) if f["id"] == feedback_id), None)
        if not item or item["status"] != "open":
            w.fail("反馈已处理或不存在，请刷新后重试")
        selected = set(item["rowIds"])
        tasks = w.tasks(db, run_id, key)
        affected = [t for t in tasks if selected & {r["rowId"] for r in w.scoped_rows(t, payload)}]
        if not affected:
            w.fail("明细分配已变更，请刷新后核对")
        if action == "reassign":
            person = db.get(User, target_id) if target_id else None
            if not person or not person.is_active:
                w.fail("请选择在用的门户账号", 422)
            scopes = payload.get("assignmentScopes")
            if scopes is None:
                scopes = {}
                for t in tasks:
                    scope = scopes.setdefault(t.group_name, {"rowIds": [r["rowId"] for r in w.scoped_rows(t, payload)], "userIds": [], "name": ""})
                    scope["userIds"].append(t.user_id)
                    scope["name"] = "、".join(db.get(User, i).full_name for i in scope["userIds"])
            if all(t.user_id == target_id for t in affected):
                w.fail("所选人员已负责这些明细，如无需调整请选择保留原分配", 422)
            for scope in scopes.values():
                scope["rowIds"] = [r for r in scope["rowIds"] if r not in selected]
            for t in tasks:
                scope = scopes[t.group_name]
                if not scope["rowIds"]:
                    db.delete(t)
                elif t in affected:
                    t.status = "draft"
                    t.version += 1
                    t.updated_at = records.now()
            scopes = {label: scope for label, scope in scopes.items() if scope["rowIds"]}
            label = f"人工调整 / {person.full_name[:70]}（{person.id}）"
            scope = scopes.setdefault(label, {"rowIds": [], "userIds": [target_id], "name": person.full_name})
            scope["rowIds"] = sorted(set(scope["rowIds"]) | selected)
            receiver = next((t for t in tasks if t.group_name == label and t.user_id == target_id and t not in db.deleted), None)
            if receiver is None:
                receiver = Assignment(id=str(uuid.uuid4()), conversion_id=run_id, file_key=key,
                    group_name=label, user_id=target_id, owner_id=uid, status="draft", version=1,
                    notification="disabled", notification_note="采购处理分配反馈后调整，仅站内待办",
                    created_at=records.now(), updated_at=records.now())
                db.add(receiver)
            else:
                receiver.status = "draft"
                receiver.version += 1
            payload["assignmentScopes"] = scopes
            payload["assignmentRule"] = "feedback_correction_v1"
            item.update(status="reassigned", targetId=target_id, targetName=person.full_name)
        elif action == "keep":
            item["status"] = "kept"
            for t in affected:
                t.version += 1
                t.updated_at = records.now()
        else:
            w.fail("不支持的处理方式", 422)
        item.update(resolution=note.strip(), resolvedAt=records.now().isoformat(), resolvedBy=uid)
        w.audit(payload, uid, "处理分配反馈：" + ("调整填写人" if action == "reassign" else "保留原分配") + "，" + note.strip())
        w.touch(review, payload)
        db.commit()
    return w.state(uid, run_id)
