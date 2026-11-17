"""Reuse cancelled sourcing or safely withdrawn direct tasks for their original operator."""
from copy import deepcopy
from datetime import date, datetime
from sqlalchemy import func

from supply_chain.models import Asset, Credit, RegistrationJob, Task
from supply_chain.sku import sku_key

NOTICE = "原寻源已取消，确认后转为本地录入；保留原取消记录，不计寻源绩效"
REIMPORT_NOTICE = "原直接录入已撤回，确认后用本表更正原任务及子品关系；保留历史，仍重新检查公司类似产品"


def duplicates(db, skus, user, *, direct=False, lock=False):
    query = db.query(Task).filter(func.upper(Task.sku).in_({sku_key(s) for s in skus})).order_by(Task.id)
    tasks = (query.populate_existing().with_for_update() if lock else query).all()
    eligible = {t.id: t for t in tasks if direct and user.is_active
                and t.requester_id == user.id and t.writeback_status == "not_ready"
                and ((t.workflow_version == 2 and t.status == "cancelled")
                     or (t.workflow_version == 3 and t.status == "needs_info"))}
    blocked = set()
    if eligible:
        query = db.query(RegistrationJob.task_id, RegistrationJob.status, RegistrationJob.progress,
                         RegistrationJob.run_token, RegistrationJob.lease_until).filter(
                             RegistrationJob.task_id.in_(eligible)).order_by(RegistrationJob.id)
        jobs = (query.with_for_update() if lock else query).all()
        with_history = {job.task_id for job in jobs}
        for job in jobs:
            
            progress = job.progress or {}
            if (eligible[job.task_id].workflow_version == 2 or job.status != "cancelled"
                    or job.run_token or job.lease_until
                    or any(progress.get(key) for key in
                           ("product_intent", "product_id", "supplier_intent", "supplier_id", "payload"))):
                blocked.add(job.task_id)
        blocked.update(tid for tid, task in eligible.items()
                       if task.workflow_version == 3 and tid not in with_history)
        blocked.update(tid for tid, in db.query(Credit.task_id).filter(
            Credit.task_id.in_(eligible), Credit.active_sku.isnot(None)))
    
    reusable = {t.sku: t for tid, t in eligible.items() if tid not in blocked and t.sku in skus}
    existing_keys = {sku_key(t.sku) for t in tasks}
    return {s for s in skus if sku_key(s) in existing_keys} - reusable.keys(), reusable


def annotate(row, reusable):
    from supply_chain.import_components import reference
    row["warnings"] = [note for note in row.get("warnings", []) if note not in {NOTICE, REIMPORT_NOTICE}]
    if row["sku"] in reusable and not reference(row):
        row["warnings"].append(REIMPORT_NOTICE if reusable[row["sku"]].workflow_version == 3 else NOTICE)


def reuse(db, task, row, batch, user):
    """Caller has locked and rechecked eligibility; confirmation still validates all data."""
    from supply_chain import service as svc

    before = {c.name: deepcopy(getattr(task, c.name)) for c in Task.__table__.columns}
    before = {key: value.isoformat() if isinstance(value, (date, datetime)) else value
              for key, value in before.items()}
    before["image_asset_ids"] = [aid for aid, in db.query(Asset.id).filter_by(
        task_id=task.id, kind="product").order_by(Asset.id)]
    task.batch_id, task.row_number = batch.id, row["row_number"]
    task.product_name, task.requirements = row["product_name"], deepcopy(row["requirements"])
    task.source_data = deepcopy(row["source_data"])
    task.coordinator_id, task.assignee_id, task.workflow_version = user.id, None, 3
    task.image_asset_id, task.selected_candidate_id = row["image_asset_id"], None
    task.status, task.outcome = "pending_assignment", None
    task.reason_code = task.reason = task.due_date = None
    task.submitted_at = task.completed_at = None
    task.writeback_status, task.writeback_message = "not_ready", None
    svc.touch(task)
    reimport = before["workflow_version"] == 3
    svc.audit(db, task, user, "direct_reimport" if reimport else "cancelled_to_direct",
              "原运营用新表更正已撤回直录任务，保留历史和原SKU" if reimport else
              "原运营将已取消寻源转为本地录入，保留历史和原SKU",
              before=before, batch_id=batch.id, row_number=task.row_number)
    return task
