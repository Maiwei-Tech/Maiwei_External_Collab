"""Original-operator changes before registration writes a product."""
from copy import deepcopy
from datetime import datetime

from fastapi import HTTPException

from supply_chain import access as acl, direct_import, service as svc
from supply_chain.models import Candidate
from supply_chain.registration_gateway import RegistrationError, validate_snapshot
from supply_chain.registration_risk import ALLOWED_CATEGORIES, category
from supply_chain.requirements import validate_requirements
from supply_chain.schemas import CandidateData

CORRECTABLE = {"awaiting_integration", "retry_wait", "failed", "blocked"}


def owner(task, user, db):
    return (task.workflow_version in {2, 3} and user.is_active
            and task.requester_id == user.id and acl.importer(user, db)
            and (task.workflow_version == 3 or task.assignee_id != user.id))


def blocked_reason(task, job, *, requirements_only=False):
    if job and job.snapshot.get("bundle_children") and not requirements_only:
        return "组合供应商方案须先撤销整套审核后修改；已有外部录入记录时须先核验子品"
    if task.status != "approved":
        return "仅已通过审核的录入失败任务可直接修改"
    allowed = CORRECTABLE | {"queued", "waiting"} if requirements_only else CORRECTABLE
    if job and job.status == "completed":
        return "商品已成功录入领星，不能在此修改"
    if job and (job.status == "running" or job.run_token or job.lease_until):
        return "录入正在执行，请稍后刷新再修改；已发送的资料须先核验"
    if not job or job.status not in allowed:
        return "当前录入状态不能修改；外部结果不确定时请先核验"
    progress = job.progress or {}
    if progress.get("product_intent") or progress.get("product_id"):
        return "已向领星提交产品资料，请先核验外部结果，不能直接修改"
    if progress.get("supplier_intent") and not progress.get("supplier_id"):
        return "供应商创建结果待核验，不能修改已发送的资料"
    return ""


def public(task, job, user, db, *, read_only=False):
    authorized = not read_only and owner(task, user, db)
    reason = blocked_reason(task, job) if authorized else "仅原需求运营可修改失败的录入资料"
    allowed = authorized and not reason
    return {
        "can_correct": allowed, "correction_block_reason": reason,
        "supplier_identity_locked": bool((job.progress or {}).get("supplier_id")),
        "category_options": list(ALLOWED_CATEGORIES),
        "correction": ({"product_name": job.snapshot["product_name"],
                        "requirements": deepcopy(job.snapshot["requirements"]),
                        "candidate": {**deepcopy(job.snapshot["candidate"]), "id": task.selected_candidate_id}}
                       if allowed else None),
    }


def correct(db, task, job, user, body, *, requirements_only=False):
    """Caller holds task then latest-job row locks; commit correction and queue together."""
    if not owner(task, user, db):
        raise HTTPException(403, "仅原需求运营可修改失败的录入资料")
    reason = blocked_reason(task, job, requirements_only=requirements_only)
    if reason:
        raise HTTPException(409, reason)
    try:
        requirements = validate_requirements(body.product_name, body.requirements,
            entry_mode="direct" if task.workflow_version == 3 else "sourcing")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    original = deepcopy(job.snapshot)
    candidate = db.query(Candidate).filter_by(id=task.selected_candidate_id, task_id=task.id).first()
    if candidate is None:
        raise HTTPException(409, "已审核候选资料缺失，请先核对任务")
    if task.workflow_version == 3:
        if not requirements_only and body.candidate is not None:
            raise HTTPException(422, "直接录入请修改原模板字段，候选资料由系统同步生成")
        try:
            checked = direct_import.snapshot(task.sku, body.product_name, requirements,
                original["image_asset_ids"], user, context=direct_import.task_context(db, task))
            data = checked["candidate"]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    elif requirements_only:
        
        data = deepcopy(original["candidate"])
    else:
        if body.candidate is None or body.candidate.id != candidate.id:
            raise HTTPException(422, "请沿用当前已审核的供应商方案")
        data = body.candidate.model_dump(exclude={"id"})
        if data.get("components"):
            raise HTTPException(422, "录入更正不能新增组合子品，请先撤销审核后由采购提交完整方案")
        original_data = CandidateData.model_validate(original["candidate"]).model_dump(exclude={"id"})
        if data == original_data:
            
            
            data = deepcopy(original["candidate"])
        else:
            svc.complete_candidate(db, task, Candidate(data=data))
    for key in ("evidence_asset_ids", "photo_asset_ids"):
        if data.get(key, []) != original["candidate"].get(key, []):
            raise HTTPException(422, "录入更正须保留原有凭证和实拍图")
    if (job.progress or {}).get("supplier_id") and any(
            data.get(key) != original["candidate"].get(key) for key in ("supplier_name", "url")):
        raise HTTPException(409, "供应商已在领星核验，请保留原供应商名称和链接")
    revised = {**original, "product_name": body.product_name,
               "requirements": deepcopy(requirements), "candidate": data}
    
    from supply_chain.registration_waiver import KEY as waiver_key
    revised.pop(waiver_key, None)
    from supply_chain.registration_direct import KEY as direct_key
    revised.pop(direct_key, None)
    if task.workflow_version == 3:
        for key in ("direct_product_role", "direct_parent_skus", "direct_component_costs", "direct_cost_source",
                    "supplier_moq_default", "purchase_freight_default"):
            revised.pop(key, None)
            if key in checked:
                revised[key] = deepcopy(checked[key])
    try:
        group = validate_snapshot(revised)
        category(revised)
    except RegistrationError as exc:
        raise HTTPException(422, str(exc)) from None
    before = {"snapshot": original, "progress": deepcopy(job.progress), "status": job.status,
              "attempts": job.attempts, "message": job.message,
              "next_attempt_at": job.next_attempt_at.isoformat() if job.next_attempt_at else None,
              "task": {"product_name": task.product_name, "requirements": deepcopy(task.requirements)},
              "candidate": deepcopy(candidate.data)}
    task.product_name, task.requirements = body.product_name, deepcopy(requirements)
    if not requirements_only or task.workflow_version == 3:
        candidate.data, candidate.updated_at = deepcopy(data), datetime.now()
    job.snapshot = deepcopy(revised)
    
    
    job.progress = {key: deepcopy(value) for key, value in (job.progress or {}).items()
                    if key in {"images", "supplier_intent", "supplier_id"}}
    job.status, job.attempts = "queued", 0
    if not requirements_only:
        job.next_attempt_at = None
    job.message = ("原运营已更新需求，按原定时间重新检查后录入；保留原审核、图片和采购绩效"
                   if requirements_only else "原运营已修改资料并重新排队录入；无需主管审批，保留原审核、图片和采购绩效")
    job.updated_at = datetime.now()
    svc.touch(task)
    svc.audit(db, task, user, "requirements" if requirements_only else "registration_correction",
              "原运营在录入前更新需求，保留寻源和审核进度" if requirements_only else "原运营修改失败资料并重新上传领星，无需主管审批",
              job_id=job.id, before=before,
              after={"snapshot": deepcopy(revised), "progress": deepcopy(job.progress), "status": job.status})
