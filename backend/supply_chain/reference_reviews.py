"""Company homogeneity exceptions: current group leaders, frozen evidence, explicit decisions."""
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json

from fastapi import HTTPException
from auth.models import Department, User
from auth.utils import is_admin
from supply_chain.models import Event, ReferenceReview, RegistrationJob, Task
from todo.models import Todo, TodoDispatch

SOURCE = "system:supply_chain_reference"
REASON = "company_product_homogeneity"


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def evidence_hash(check):
    return digest(sorted({json.dumps(item, ensure_ascii=False, sort_keys=True) for item in check.get("matches", [])}))


def latest(db, job_id, *, lock=False):
    query = db.query(ReferenceReview).filter_by(job_id=job_id).order_by(ReferenceReview.id.desc())
    return (query.with_for_update() if lock else query).first()


def leaders(db, task):
    """Use equal department memberships; walk to the nearest active, non-self head."""
    owner = db.get(User, task.requester_id)
    if not owner or not owner.is_active:
        return []
    departments = {row.id: row for row in db.query(Department).all()}
    head_ids = {uid for row in departments.values() for uid in (row.head_user_ids or [])
                if type(uid) is int and uid != owner.id}
    people = {row.id: row for row in db.query(User).filter(User.id.in_(head_ids), User.is_active.is_(True))}
    memberships = set(owner.department_ids)
    ancestors = set()
    for did in memberships:
        seen = {did}
        row = departments.get(did)
        while row and row.parent_id not in seen:
            seen.add(row.parent_id)
            ancestors.add(row.parent_id)
            row = departments.get(row.parent_id)
    selected = {}
    for did in memberships - ancestors:
        seen = set()
        while did in departments and did not in seen:
            seen.add(did)
            row = departments[did]
            found = [people[uid] for uid in row.head_user_ids or [] if uid in people]
            if found:
                selected.update((person.id, person) for person in found)
                break
            did = row.parent_id
    return sorted(selected.values(), key=lambda person: person.id)


def safe_job(task, job):
    progress = job.progress or {}
    return (job.task_id == task.id and job.snapshot.get("sku") == task.sku
            and job.snapshot.get("requester_id") == task.requester_id
            and task.status == "approved" and task.workflow_version in {2, 3} and job.status == "blocked"
            and not job.run_token and not job.lease_until and not progress.get("product_intent")
            and not progress.get("product_id")
            and not (progress.get("supplier_intent") and not progress.get("supplier_id")))


def same_context(review, job, check):
    return (review.snapshot_hash == digest(job.snapshot) and review.match_hash == evidence_hash(check))


def close_todos(db, review, message):
    if not review.reviewer_ids:
        return
    for row in db.query(TodoDispatch).filter(TodoDispatch.source_key == SOURCE,
            TodoDispatch.external_id.startswith(f"sc-ref:{review.id}:u:")):
        if row.todo and row.todo.status == "pending":
            row.todo.status, row.todo.completed_at = "done", datetime.now()
            row.todo.description = (row.todo.description or "") + "\n" + message


def mark_progress(job, review, people):
    message = ("等待组长复核：" + "、".join(p.full_name or p.username for p in people) if people else
               "待分配组长复核：请在员工部门中维护在职组长，系统会自动更新待办")
    info = {"id": review.id, "status": review.status,
            "reviewer_names": [p.full_name or p.username for p in people]}
    job.progress = {**(job.progress or {}), "reference_review": info}
    if review.status == "pending":
        job.message = message
        check = (job.progress.get("checks") or {}).get("company_reference", {})
        job.progress = {**job.progress, "checks": {**job.progress.get("checks", {}), "company_reference": {
            **check, "status": "pending_leader_review", "message": "公司已有类似产品，" + message}}}
    return info


def assign_todos(db, task, job, review):
    people = leaders(db, task)
    current = {person.id: person for person in people}
    if not people and not review.reviewer_ids:
        mark_progress(job, review, people)
        return review
    if review.reviewer_ids != list(current):
        review.reviewer_ids = list(current)
        review.version += 1
    rows = {row.assignee_id: row for row in db.query(TodoDispatch).filter(
        TodoDispatch.source_key == SOURCE, TodoDispatch.external_id.startswith(f"sc-ref:{review.id}:u:")).order_by(TodoDispatch.id)}
    for uid, row in rows.items():
        if uid not in current and row.todo and row.todo.status == "pending":
            row.todo.status, row.todo.completed_at = "done", datetime.now()
    owner = db.get(User, task.requester_id)
    for person in people:
        row = rows.get(person.id)
        if row and (not row.todo or row.todo.status == "pending"):
            continue
        title = f"类似产品复核 · {task.sku} · {job.snapshot['product_name']}"[:200]
        todo = Todo(user_id=person.id, title=title, status="pending", priority="normal",
            description=f"申请人：{owner.full_name or owner.username}\nSKU：{task.sku}\n商品：{job.snapshot['product_name']}\n"
                        "公司已有类似产品，请核对后明确批准或不批准。批准仅放行本次同质化拦截，系统继续原录入任务；其余检查仍执行。\n"
                        "请进入复核页审批，勾选待办完成不代表批准。")
        row = TodoDispatch(todo=todo, assignee_id=person.id, source_key=SOURCE,
            external_id=f"sc-ref:{review.id}:u:{person.id}:v:{review.version}", source_name="类似产品组长复核",
            title=title, source_url=f"/#/supply-chain-reference-review/index?review={review.id}",
            request_hash=digest([review.job_id, review.snapshot_hash, review.match_hash]), notification_status="pending")
        db.add(row)
    mark_progress(job, review, people)
    db.flush()
    return review


def ensure(db, task, job, check, actor=None):
    """Caller holds the registration-job row lock; no network or commit here."""
    if not safe_job(task, job) or check.get("reason_code") != REASON or not check.get("matches"):
        raise HTTPException(409, "当前不是可申请的同质化拦截，或外部结果待核验，请先刷新")
    review = latest(db, job.id, lock=True)
    if review and same_context(review, job, check) and review.status in {"pending", "approved", "rejected"}:
        if review.status == "pending":
            assign_todos(db, task, job, review)
        elif review.status == "rejected":
            job.message = "组长未批准本次录入，继续保留同质化拦截" + ("：" + review.note if review.note else "")
        return review
    if review and review.status == "pending":
        review.status, review.updated_at = "obsolete", datetime.now()
        review.version += 1
        close_todos(db, review, "资料或匹配依据已变化，本轮待办已结束。")
    review = ReferenceReview(task_id=task.id, job_id=job.id, snapshot_hash=digest(job.snapshot),
                             match_hash=evidence_hash(check), matches=deepcopy(check["matches"]))
    db.add(review)
    db.flush()
    db.add(Event(task_id=task.id, action="reference_review_requested", actor_id=actor.id if actor else 0,
        actor_name=(actor.full_name or actor.username) if actor else "系统（领星录入）",
        note="公司类似产品拦截，提交所属组长复核", snapshot={"review_id": review.id, "job_id": job.id,
            "snapshot_hash": review.snapshot_hash, "match_hash": review.match_hash}))
    return assign_todos(db, task, job, review)


def approved(db, run, check):
    review = latest(db, run["id"])
    return review if (review and review.status == "approved" and review.task_id == run["task_id"]
                      and review.snapshot_hash == digest(run["snapshot"]) and review.match_hash == evidence_hash(check)) else None


def public(db, task, job, user, *, read_only=False):
    review = latest(db, job.id)
    check = (job.progress or {}).get("checks", {}).get("company_reference", {})
    valid = review and same_context(review, job, check)
    return {"id": review.id if valid else None, "status": review.status if valid else None,
        "reviewer_names": [p.full_name or p.username for p in leaders(db, task)] if valid and review.status == "pending" else [],
        "can_request": not read_only and user.is_active and (user.id == task.requester_id or is_admin(user))
            and safe_job(task, job) and check.get("reason_code") == REASON and bool(check.get("matches"))
            and (not valid or review.status == "obsolete")}


def maintain(sessions, *, limit=30):
    """Bounded fair rotation; close obsolete tasks and follow current group leadership."""
    from todo import cards
    with sessions() as db:
        ids = db.query(ReferenceReview.id, ReferenceReview.job_id).filter_by(status="pending").order_by(
            ReferenceReview.updated_at, ReferenceReview.id).limit(limit).all()
    if not ids:
        return
    for rid, jid in ids:
        with sessions.begin() as db:
            job = db.query(RegistrationJob).filter_by(id=jid).with_for_update().one_or_none()
            review = db.query(ReferenceReview).filter_by(id=rid).with_for_update().one_or_none()
            if not review or review.status != "pending":
                continue
            task = db.get(Task, review.task_id)
            newest = db.query(RegistrationJob.id).filter_by(task_id=review.task_id).order_by(RegistrationJob.id.desc()).first()
            check = (job.progress or {}).get("checks", {}).get("company_reference", {}) if job else {}
            if job and job.status in {"running", "queued", "retry_wait", "waiting"} and task and task.status == "approved":
                review.updated_at = datetime.now()
                continue
            if not task or not job or not newest or newest[0] != jid or not safe_job(task, job) or not same_context(review, job, check):
                review.status = "obsolete"
                review.version += 1
                close_todos(db, review, "本轮复核已失效，请以商品最新资料和录入状态为准。")
                if job:
                    mark_progress(job, review, [])
            else:
                assign_todos(db, task, job, review)
            review.updated_at = datetime.now()
    with sessions() as db:
        notifications = [rid for rid, in db.query(TodoDispatch.id).filter(
            TodoDispatch.source_key == SOURCE, TodoDispatch.notification_status == "pending",
            TodoDispatch.todo.has(Todo.status == "pending")).order_by(TodoDispatch.id).limit(10)]
    for rid in notifications:
        with sessions() as db:
            cards.deliver(db, rid)
