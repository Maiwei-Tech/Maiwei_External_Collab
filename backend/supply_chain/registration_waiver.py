"""Explicit operator waiver of AI screening, bound to one job and frozen snapshot."""
import hashlib
import json
from copy import deepcopy
from datetime import datetime

from fastapi import HTTPException

from supply_chain.registration_correction import blocked_reason, owner

KEY = "manual_risk_waiver"


def fingerprint(snapshot):
    data = {k: v for k, v in snapshot.items() if k != KEY}
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def receipt(snapshot, *, job_id, task_id, approval_version):
    item = snapshot.get(KEY)
    if (not isinstance(item, dict) or item.get("job_id") != job_id or item.get("task_id") != task_id
            or item.get("sku") != snapshot.get("sku") or item.get("approval_version") != approval_version
            or item.get("snapshot_hash") != fingerprint(snapshot) or not item.get("actor_id")
            or not str(item.get("reason") or "").strip()):
        return None
    return item


def eligible(task, job):
    progress = (job.progress or {}) if job else {}
    return bool(job and job.task_id == task.id and job.snapshot.get("sku") == task.sku
                and not blocked_reason(task, job) and job.status == "blocked"
                and progress.get("stage") == "compliance"
                and progress.get("checks", {}).get("compliance", {}).get("status") == "failed")


def public(task, job, user, db, *, read_only=False):
    item = receipt(job.snapshot, job_id=job.id, task_id=task.id, approval_version=job.approval_version)
    return {"can_skip_risk": not read_only and owner(task, user, db) and eligible(task, job),
            "risk_waiver": ({k: item[k] for k in ("actor_name", "reason", "confirmed_at")} if item else None)}


def waive(db, task, job, user, body):
    from supply_chain import service as svc
    if not owner(task, user, db):
        raise HTTPException(403, "仅原需求运营可人工确认跳过本任务风险筛查")
    if not eligible(task, job) or job.id != body.job_id:
        raise HTTPException(409, "当前不是可人工放行的风险拦截任务，请刷新核对；外部结果不确定时须先核验")
    previous = deepcopy((job.progress or {}).get("checks", {}).get("compliance", {}))
    item = {"job_id": job.id, "task_id": task.id, "sku": task.sku,
            "approval_version": job.approval_version, "snapshot_hash": fingerprint(job.snapshot),
            "actor_id": user.id, "actor_name": svc.name(user), "reason": body.reason,
            "confirmed_at": datetime.now().isoformat()}
    job.snapshot = {**deepcopy(job.snapshot), KEY: item}
    job.progress = {k: v for k, v in (job.progress or {}).items() if k != "stall_notified"}
    job.status, job.next_attempt_at, job.attempts = "queued", None, 0
    job.message = "原运营已人工确认跳过本版AI风险筛查并排队录入；基础资料与外部防重复核验仍执行"
    job.updated_at = datetime.now()
    svc.ensure_archive(db, task, user)
    svc.touch(task)
    svc.audit(db, task, user, "registration_risk_waiver", body.reason,
              job_id=job.id, waiver=item, previous_risk=previous)
