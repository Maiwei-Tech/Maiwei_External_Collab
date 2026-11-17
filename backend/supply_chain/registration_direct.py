"""管理员或原开发人单次直录授权；绑定已审核任务及资料，不替代外部防重与结果核验。"""
import hashlib
import json
from copy import deepcopy
from datetime import datetime

from fastapi import HTTPException

from auth.utils import is_admin
from supply_chain.registration_correction import owner

KEY = "admin_direct_registration"
STEPS = {"category": "品类白名单", "compliance": "AI风险筛查", "similar_margin": "同类图搜与毛利"}


def fingerprint(snapshot):
    data = {k: v for k, v in snapshot.items() if k != KEY}
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def receipt(snapshot, *, job_id, task_id, approval_version):
    item = snapshot.get(KEY)
    if (not isinstance(item, dict) or item.get("job_id") != job_id or item.get("task_id") != task_id
            or item.get("sku") != snapshot.get("sku") or item.get("approval_version") != approval_version
            or item.get("snapshot_hash") != fingerprint(snapshot) or not item.get("actor_id")
            or item.get("actor_role") not in {"admin", "requester"}
            or (item.get("actor_role") == "requester" and item["actor_id"] != snapshot.get("requester_id"))
            or item.get("skipped_steps") != list(STEPS)
            or not str(item.get("reason") or "").strip()):
        return None
    return item


def blocked_reason(task, job):
    if task.workflow_version not in {2, 3} or task.status != "approved":
        return "仅已审核或已确认直录的商品可直接录入"
    if not job or job.task_id != task.id or job.snapshot.get("sku") != task.sku:
        return "当前没有对应的已审核录入资料"
    if job.status == "completed":
        return "商品已完成领星录入"
    if job.status == "running" or job.run_token or job.lease_until:
        return "录入正在执行，请刷新后核对结果"
    if job.status not in {"queued", "waiting", "retry_wait", "failed", "blocked", "awaiting_integration"}:
        return "外部结果或资料存在冲突，请先核验，不重复创建"
    progress = job.progress or {}
    if progress.get("product_intent") or progress.get("product_id"):
        return "已发送商品创建请求，须先核验外部结果，不能直接重建"
    if progress.get("supplier_intent") and not progress.get("supplier_id"):
        return "供应商创建结果待核验，不能重复创建"
    return ""


def public(task, job, user, db, *, read_only=False):
    allowed = not read_only and user.is_active and (is_admin(user) or owner(task, user, db))
    reason = blocked_reason(task, job) if allowed else ""
    item = receipt(job.snapshot, job_id=job.id, task_id=task.id, approval_version=job.approval_version)
    return {"can_direct_register": allowed and not reason and not (item and job.status == "queued"), "direct_registration_block_reason": reason,
            "direct_registration": ({k: item[k] for k in ("actor_name", "actor_role", "reason", "confirmed_at", "skipped_steps")} if item else None)}


def authorize(db, task, job, user, body):
    from supply_chain import service as svc
    from supply_chain.registration_gateway import RegistrationError, validate_snapshot, purchase_remark, quote_moq
    if not user.is_active or not (is_admin(user) or owner(task, user, db)):
        raise HTTPException(403, "仅管理员或该产品的原开发人可直接录入领星并跳过业务筛查")
    reason = blocked_reason(task, job)
    if reason or job.id != body.job_id:
        raise HTTPException(409, reason or "录入版本已更新，请刷新后再操作")
    if receipt(job.snapshot, job_id=job.id, task_id=task.id, approval_version=job.approval_version) and job.status == "queued":
        raise HTTPException(409, "本次直接录入已排队，请勿重复提交")
    from supply_chain.registration import backfill_purchaser
    before = deepcopy(job.snapshot)
    backfill_purchaser(job, db)
    try:
        group = validate_snapshot(job.snapshot)
        purchase_remark(job.snapshot)
        if not group:
            quote_moq(job.snapshot)
            if not str(job.snapshot["requirements"].get("所属品类") or "").strip():
                raise RegistrationError("领星所属品类不能为空，请先补齐资料", status="blocked")
    except RegistrationError as exc:
        raise HTTPException(422, str(exc)) from None
    original, previous = deepcopy(job.snapshot), deepcopy(job.progress or {})
    item = {"job_id": job.id, "task_id": task.id, "sku": task.sku,
            "approval_version": job.approval_version, "snapshot_hash": fingerprint(original),
            "actor_id": user.id, "actor_name": svc.name(user), "actor_role": "admin" if is_admin(user) else "requester",
            "reason": body.reason, "confirmed_at": datetime.now().isoformat(), "skipped_steps": list(STEPS)}
    job.snapshot = {**original, KEY: item}
    job.progress = {k: v for k, v in previous.items() if k != "stall_notified"}
    job.status, job.next_attempt_at, job.attempts = "queued", None, 0
    job.message = "直接录入已优先排队；跳过业务筛查，仍核验资料、防重复和领星回执"
    job.updated_at = datetime.now()
    svc.touch(task)
    svc.audit(db, task, user, "registration_direct_authorized", body.reason,
              job_id=job.id, authorization=item, submitted_snapshot=original, previous_snapshot=before, previous_progress=previous)
