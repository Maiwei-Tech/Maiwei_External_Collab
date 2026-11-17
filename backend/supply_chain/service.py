"""Sourcing state transitions and immutable review evidence."""
from datetime import date, datetime, timedelta
import os

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import defer

from auth.models import User
from supply_chain import access as acl, source
from supply_chain.models import Asset, Candidate, Credit, Event, Task, RegistrationJob, ImportBatch
from supply_chain.requirements import normalize_requirements

STATES = ("pending_assignment", "needs_info", "assigned", "sourcing", "returned", "pending_review", "approved", "rejected", "failed", "cancelled")
TERMINAL = {"approved", "rejected", "failed", "cancelled"}


REGISTRATION_DELAY_SECONDS = int(os.environ.get("SUPPLY_CHAIN_REGISTRATION_DELAY_SECONDS", "3600"))


def name(user):
    return user.full_name or user.username


def version(t, expected):
    if t.version != expected:
        raise HTTPException(409, "任务已更新，请刷新后再操作")


def audit(db, t, user, action, note="", **snapshot):
    db.add(Event(task_id=t.id, actor_id=user.id, actor_name=name(user), action=action, note=note,
                 snapshot={"status": t.status, "version": t.version, "assignee_id": t.assignee_id, **snapshot}))


def touch(t):
    t.version += 1
    t.updated_at = datetime.now()


def asset_data(a):
    return {k: getattr(a, k) for k in ("id", "filename", "kind", "mime", "size", "created_at")}


def public_source(data):
    return {k: v for k, v in (data or {}).items() if k != "expected" and not k.startswith("_")}


def submitted_evidence(db, tid):
    used = set()
    for snapshot, in db.query(Event.snapshot).filter_by(task_id=tid, action="submit"):
        used.update((snapshot.get("candidate") or {}).get("evidence_asset_ids", []))
        used.update((snapshot.get("candidate") or {}).get("photo_asset_ids", []))
    return used


def protected_evidence(db, tid):
    used = submitted_evidence(db, tid)
    for data, in db.query(Candidate.data).filter_by(task_id=tid):
        used.update(data.get("evidence_asset_ids", []))
        used.update(data.get("photo_asset_ids", []))
    return used


def cancellation_data(event):
    return ({"reason": event.note, "actor_id": event.actor_id, "actor_name": event.actor_name,
             "created_at": event.created_at} if event is not None else None)


def cancellations(db, task_ids):
    if not task_ids:
        return {}
    latest = (db.query(func.max(Event.id).label("id")).filter(Event.task_id.in_(task_ids), Event.action == "cancel")
              .group_by(Event.task_id).subquery())
    return {e.task_id: cancellation_data(e) for e in db.query(Event).join(latest, Event.id == latest.c.id)}


def task_data(t, user, db, detail=False, names=None, read_only=False, cancellation_by_task=None, upload_times=None):
    from supply_chain.direct_import import can_recover
    names = names if names is not None else dict(db.query(User.id, User.full_name).all())
    result = {c.name: getattr(t, c.name) for c in Task.__table__.columns}
    result["uploaded_at"] = (upload_times.get(t.batch_id) if upload_times is not None else
                             db.query(ImportBatch.created_at).filter_by(id=t.batch_id).scalar())
    result["source_data"] = public_source(t.source_data)
    result["requirements"] = normalize_requirements(t.requirements,
        entry_mode="direct" if t.workflow_version == 3 else "sourcing")
    
    result.update(requester_name=names.get(t.requester_id, "历史运营"), assignee_name=names.get(t.assignee_id, "待分配"),
                  reviewer_id=acl.reviewer_id(t), reviewer_name=names.get(acl.reviewer_id(t)),
                  can_edit_requirements=acl.can_edit_requirements(t, user, db),
                  can_edit_assets=acl.can_edit_assets(t, user, db),
                  can_edit_cancelled_product=acl.can_edit_cancelled_product(t, user, db),
                  can_assign=t.workflow_version != 3 and acl.manager(user, db) and t.status in {"pending_assignment", "assigned", "sourcing", "returned"},
                  can_source=acl.can_source(t, user, db),
                  can_withdraw_requirements=acl.can_withdraw_requirements(t, user, db),
                  can_withdraw_submission=acl.can_withdraw_submission(t, user, db),
                  can_cancel=acl.can_cancel(t, user, db),
                  can_review=acl.can_review(t, user, db) and t.status == "pending_review",
                  can_revoke=(can_recover(t, user, db) if t.workflow_version == 3 else acl.manager(user, db)) and t.status in {"approved", "rejected"} and not writeback_busy(t),
                  can_retry_writeback=t.workflow_version == 1 and acl.manager(user, db) and t.status == "approved" and t.writeback_status != "success" and not writeback_busy(t))
    result["read_only"] = read_only
    result["can_forward_reference"] = (not read_only and t.status == "approved"
                                        and t.workflow_version != 3 and acl.manager(user, db))
    result["cancellation"] = None
    if read_only:
        for key in result:
            if key.startswith("can_"):
                result[key] = False
    if detail:
        from supply_chain.bundle import related_tasks
        result["procurement_parent_id"] = (t.source_data or {}).get("_bundle_parent_id")
        result["procurement_children"] = [{"id": child.id, "sku": child.sku, "product_name": child.product_name,
                                           "status": child.status} for child in (related_tasks(db, t) if (t.source_data or {}).get("_bundle_children") else [])]
        for child in result["procurement_children"]:
            child_job = db.query(RegistrationJob).filter_by(task_id=child["id"]).order_by(RegistrationJob.id.desc()).first()
            child["registration_message"] = child_job.message if child_job else "尚未生成录入任务"
        from supply_chain.notifications import ACTION as notice_action, public as public_notice
        notice = (db.query(Event).filter_by(task_id=t.id, action=notice_action)
                  .filter(Event.snapshot["recipient_id"].as_integer() == acl.reviewer_id(t))
                  .order_by(Event.id.desc()).first())
        result["review_notification"] = public_notice(notice)
        from supply_chain.archive import public as public_archive
        batch = db.query(ImportBatch).options(defer(ImportBatch.content)).filter_by(id=t.batch_id).first() if t.workflow_version in {2, 3} and t.batch_id else None
        result["archive"] = public_archive(batch)
        if result["archive"]:
            result["archive"]["can_retry"] = result["archive"]["can_retry"] and not read_only and t.requester_id == user.id and acl.importer(user, db)
        from supply_chain.registration import public_progress, reversible, RETRYABLE, UNCERTAIN
        job = db.query(RegistrationJob).filter_by(task_id=t.id).order_by(RegistrationJob.id.desc()).first()
        from supply_chain.registration_risk import ALLOWED_CATEGORIES
        result["requirements_edit_block_reason"] = ("当前为只读预览，不能修改" if read_only else
            acl.requirements_edit_block_reason(t, user, db, job))
        result["can_edit_requirements"] = not result["requirements_edit_block_reason"]
        result["requirement_category_options"] = list(ALLOWED_CATEGORIES) if t.workflow_version in {2, 3} else []
        result["registration"] = ({"id": job.id, "status": job.status, "message": job.message,
                                   "entry_mode": job.snapshot.get("entry_mode", "sourcing"),
                                   "steps": public_progress(job), "attempts": job.attempts,
                                   "purchaser_name": job.snapshot.get("purchaser"),
                                   "supplier_moq_default": job.snapshot.get("supplier_moq_default"),
                                   "purchase_freight_default": job.snapshot.get("purchase_freight_default"),
                                   "can_retry": not read_only and (can_recover(t, user, db) or (acl.requirements_owner(t, user, db) and t.assignee_id != user.id)) and t.status == "approved" and job.status in RETRYABLE,
                                   "start_at": job.next_attempt_at if job.status in {"queued", "waiting"} else None,
                                   
                                   "can_clear_intent": not read_only and acl.manager(user, db)
                                                       and t.status == "approved" and job.status in UNCERTAIN
                                                       and not (job.progress or {}).get("lingxing_images_intent"),
                                   "created_at": job.created_at, "updated_at": job.updated_at} if job else None)
        if job:
            from supply_chain.registration_correction import public as public_correction
            result["registration"].update(public_correction(t, job, user, db, read_only=read_only))
            from supply_chain.registration_waiver import public as public_waiver
            result["registration"].update(public_waiver(t, job, user, db, read_only=read_only))
            from supply_chain.registration_direct import public as public_direct
            result["registration"].update(public_direct(t, job, user, db, read_only=read_only))
            from supply_chain import reference_reviews
            result["registration"]["reference_review"] = reference_reviews.public(db, t, job, user, read_only=read_only)
            if result["registration"]["reference_review"]["status"] == "pending":
                result["registration"]["can_retry"] = False
                result["registration"]["can_direct_register"] = False
        if job and not reversible(job):
            result["can_revoke"] = False
        if result["procurement_parent_id"]:
            result["can_revoke"] = False
        child_ids = [child["id"] for child in result["procurement_children"]]
        if child_ids and any(not reversible(j) for j in db.query(RegistrationJob).filter(RegistrationJob.task_id.in_(child_ids))):
            result["can_revoke"] = False
        result["candidates"] = [{**c.data, "id": c.id, "author_id": c.author_id, "updated_at": c.updated_at} for c in db.query(Candidate).filter_by(task_id=t.id).order_by(Candidate.id).all()]
        
        from supply_chain import profit as profit_calc
        chosen = next((c for c in result["candidates"] if c["id"] == t.selected_candidate_id),
                      result["candidates"][0] if result["candidates"] else None)
        result["profit"] = profit_calc.current_estimate(t.requirements, chosen)
        protected = protected_evidence(db, t.id)
        historical = submitted_evidence(db, t.id)
        editable = result["can_source"] or result["can_edit_assets"]
        result["assets"] = [{**asset_data(a), "is_historical": a.id in historical, "can_delete": editable and a.kind == "evidence" and a.id not in protected} for a in db.query(Asset).options(defer(Asset.content)).filter_by(task_id=t.id).order_by(Asset.id).all()]
        events = db.query(Event).filter_by(task_id=t.id).order_by(Event.id).all()
        from supply_chain.registration_duplicates import public_audit
        result["events"] = [{"id": e.id, "action": e.action, "actor_name": e.actor_name, "note": e.note, "created_at": e.created_at, "snapshot": public_audit(e.snapshot)} for e in events]
        if t.status == "cancelled":
            result["cancellation"] = cancellation_data(next((e for e in reversed(events) if e.action == "cancel"), None))
    elif t.status == "cancelled":
        feedback = cancellation_by_task if cancellation_by_task is not None else cancellations(db, [t.id])
        result["cancellation"] = feedback.get(t.id)
    return result


def check_assign(t, payload):
    version(t, payload.version)
    if t.workflow_version == 3:
        raise HTTPException(422, "运营直接录入不分配寻源任务")
    if t.workflow_version == 2 and payload.assignee_id == t.requester_id:
        raise HTTPException(422, "需求运营不能同时承担本人任务的采购寻源和终审")
    if t.status not in {"pending_assignment", "assigned", "sourcing", "returned"}:
        raise HTTPException(422, "此状态不能分配，请先退回或重新提交")
    if "due_date" in payload.model_fields_set and payload.due_date and payload.due_date < date.today():
        raise HTTPException(422, "截止日期不能早于今天")


def assign(db, t, user, payload):
    before = t.assignee_id
    t.assignee_id = payload.assignee_id
    if "due_date" in payload.model_fields_set:
        t.due_date = payload.due_date
    t.status = "assigned"
    touch(t)
    audit(db, t, user, "assign", payload.reason, previous_assignee_id=before)


def candidate_for(db, t, cid):
    c = db.query(Candidate).filter_by(id=cid, task_id=t.id).first()
    if c is None:
        raise HTTPException(422, "请选择本任务的供应商方案")
    return c


def check_evidence(db, t, ids):
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "证据附件重复")
    count = db.query(Asset.id).filter(Asset.id.in_(ids), Asset.task_id == t.id, Asset.kind == "evidence").count()
    if count != len(ids):
        raise HTTPException(422, "证据只能引用本任务的附件")


def complete_candidate(db, t, c):
    from supply_chain.bundle import normalize as normalize_bundle
    c.data = normalize_bundle(t, c.data, complete=True)
    labels = {"supplier_name": "供应商名称", "platform": "来源平台", "url": "商品链接", "sku_spec": "采购商品规格", "price": "报价", "moq": "起订量", "net_weight_g": "净重",
              "product_length_cm": "商品长", "product_width_cm": "商品宽", "product_height_cm": "商品高"}
    component = (t.source_data or {}).get("_bundle_parent_id")
    if c.data.get("components"):
        for key in ("supplier_name", "platform", "url", "moq"):
            labels.pop(key, None)
    if component:
        for key in ("net_weight_g", "product_length_cm", "product_width_cm", "product_height_cm"):
            labels.pop(key, None)
        if c.data.get("purchase_freight") != 0:
            raise HTTPException(422, "采购子品物流费由整套父品统一核算，不能重复计入")
    if t.workflow_version != 2:
        labels.update(lead_days="交期",
                      package_length_cm="包装长", package_width_cm="包装宽", package_height_cm="包装高", gross_weight_g="毛重",
                      measure_source="尺寸重量来源", evidence_asset_ids="报价或测量证据")
    missing = [label for key, label in labels.items() if c.data.get(key) is None or c.data.get(key) == "" or c.data.get(key) == []]
    if t.workflow_version == 2:
        missing.extend(label for key, label in {"product_price": "商品单价（不含物流）", "purchase_freight": "整套采购物流费" if c.data.get("components") else "每件采购物流费"}.items() if c.data.get(key) is None)
    if missing:
        raise HTTPException(422, "请补全：" + "、".join(missing))
    if t.workflow_version == 2 and not component and any(c.data[key] <= 0 for key in ("product_length_cm", "product_width_cm", "product_height_cm")):
        raise HTTPException(422, "商品长宽高必须大于0")
    if t.workflow_version != 2 and c.data["gross_weight_g"] < c.data["net_weight_g"]:
        raise HTTPException(422, "包装毛重不能小于商品净重")
    check_evidence(db, t, c.data.get("evidence_asset_ids") or [])
    check_photos(db, t, c.data.get("photo_asset_ids") or [])


def check_photos(db, t, ids):
    check_evidence(db, t, ids)
    if len(ids) > 6 or db.query(Asset.id).filter(Asset.id.in_(ids), ~Asset.mime.in_({"image/png", "image/jpeg", "image/webp"})).first():
        raise HTTPException(422, "实拍图最多6张，只能选择本任务的 PNG/JPG/WEBP 图片")


def submit(db, t, user, payload):
    acl.require_source(t, user, db)
    version(t, payload.version)
    if payload.outcome == "found":
        c = candidate_for(db, t, payload.candidate_id)
        complete_candidate(db, t, c)
        t.selected_candidate_id = c.id
    else:
        if not payload.reason_code or not payload.reason:
            raise HTTPException(422, "找不到供应商时必须选择原因并填写备注")
        t.selected_candidate_id = None
    t.outcome, t.reason_code, t.reason = payload.outcome, payload.reason_code, payload.reason
    t.status = "pending_review"
    t.submitted_at = datetime.now()
    touch(t)
    audit(db, t, user, "submit", payload.reason, outcome=t.outcome, candidate_id=t.selected_candidate_id,
          candidate=(c.data if payload.outcome == "found" else None))


def transfer_review(db, t, user, payload):
    acl.require_manager(user, db)
    version(t, payload.version)
    if t.workflow_version != 2 or t.status != "pending_review":
        raise HTTPException(422, "仅待运营审核的寻源任务可转交审核")
    reviewer = db.get(User, payload.reviewer_id)
    if reviewer is None or not reviewer.is_active or not acl.importer(reviewer, db) or reviewer.id == t.assignee_id:
        raise HTTPException(422, "请选择有运营权限的在职审核人，不能转交给本任务寻源人")
    previous_id = acl.reviewer_id(t)
    if previous_id == reviewer.id:
        raise HTTPException(409, "该任务已由此运营审核，请刷新后核对")
    t.source_data = {**(t.source_data or {}), "_reviewer_id": reviewer.id}
    touch(t)
    audit(db, t, user, "transfer_review", payload.reason,
          previous_reviewer_id=previous_id, reviewer_id=reviewer.id, reviewer_name=name(reviewer),
          requester_id=t.requester_id, developer_unchanged=True)


def review(db, t, user, payload):
    acl.require_reviewer(t, user, db)
    version(t, payload.version)
    if t.status != "pending_review":
        raise HTTPException(422, "仅待审核任务可审核")
    if payload.decision == "approve":
        if t.outcome != "found":
            raise HTTPException(422, "未找到供应商的任务不能审核通过")
        c = candidate_for(db, t, t.selected_candidate_id)
        complete_candidate(db, t, c)
        worker = db.get(User, t.assignee_id)
        if worker is None:
            raise HTTPException(422, "寻源人员记录缺失")
        if db.query(Credit.id).filter(Credit.active_sku == t.sku).first():
            raise HTTPException(409, "此 SKU 已有有效绩效，不能重复确认")
        t.status = "approved"
        t.completed_at = datetime.now()
        t.writeback_status = "pending" if t.workflow_version == 1 else "not_ready"
        db.add(Credit(task_id=t.id, active_sku=t.sku, sku=t.sku, product_name=t.product_name,
                      user_id=worker.id, user_name=name(worker), approved_by=user.id, approved_at=t.completed_at))
    elif payload.decision == "reject":
        
        
        if t.outcome != "found":
            raise HTTPException(422, "这个任务没有提交供应商方案，请用「找不到供应商」关闭")
        if not payload.reason:
            raise HTTPException(422, "请填写否决原因")
        t.status = "rejected"
        t.completed_at = datetime.now()
        t.writeback_status = "not_ready"
    elif payload.decision == "close_failed":
        if t.outcome != "not_found":
            raise HTTPException(422, "此任务已提交供应商，请退回修改而非按找不到关闭")
        if not payload.reason:
            raise HTTPException(422, "请填写结束原因")
        t.status = "failed"
        t.completed_at = datetime.now()
    else:
        if not payload.reason:
            raise HTTPException(422, "请填写退回原因")
        t.status = "needs_info" if payload.decision == "return_to_operator" else "returned"
        if payload.decision == "return_to_operator" and t.workflow_version != 2:
            t.assignee_id = None
    touch(t)
    audit(db, t, user, payload.decision, payload.reason, candidate_id=t.selected_candidate_id)
    if payload.decision == "approve" and t.workflow_version == 2:
        from copy import deepcopy
        requester = db.get(User, t.requester_id)
        ensure_archive(db, t, requester)
        images = [a.id for a in db.query(Asset.id).filter_by(task_id=t.id, kind="product").order_by(Asset.id)]
        from supply_chain.registration_duplicates import POLICY_KEY, POLICY_VERSION
        snapshot = {POLICY_KEY: POLICY_VERSION, "sku": t.sku, "product_name": t.product_name,
                    "requirements": normalize_requirements(t.requirements, entry_mode="sourcing"),
                    "candidate": c.data, "image_asset_ids": images,
                    "requester_id": t.requester_id, "developer": name(requester),
                    "purchaser_id": worker.id, "purchaser": name(worker),
                    "approved_by": user.id, "approved_at": t.completed_at.isoformat(), "review_note": payload.reason,
                    "risk_checks": {"category": "pending", "compliance": "pending", "similar_margin": "pending"}}
        start_at = datetime.now() + timedelta(seconds=REGISTRATION_DELAY_SECONDS)
        from supply_chain.bundle import prepare_children
        prepare_children(db, t, snapshot, start_at, user)
        
        db.add(RegistrationJob(task_id=t.id, approval_version=t.version, snapshot=deepcopy(snapshot), status="queued",
                               next_attempt_at=start_at,
                               message="已确认通过，将于 %s 开始自动录入领星；当前未向领星发送产品资料"
                                       % start_at.strftime("%m-%d %H:%M")))
        audit(db, t, user, "registration_pending", "已加入领星录入队列，%s 开始" % start_at.strftime("%m-%d %H:%M"),
              approval_version=t.version, start_at=start_at.isoformat())


def ensure_archive(db, t, requester):
    from supply_chain.archive import enqueue
    batch = db.query(ImportBatch).filter_by(id=t.batch_id).with_for_update().first()
    if batch and batch.archive_status == "not_requested":
        enqueue(batch, name(requester))


def writeback_busy(t):
    return t.writeback_status == "running" and t.updated_at > datetime.now() - timedelta(minutes=5)


def check_writeback_idle(t):
    if writeback_busy(t):
        raise HTTPException(409, "商品资料正在回填，请稍后刷新；中断超过 5 分钟后可重试")


def external_writeback(sku, candidate, expected, actor):
    try:
        result = source.writeback(sku, candidate, expected, actor)
        return result if result.get("status") in {"success", "unmatched", "conflict"} else {"status": "failed"}
    except Exception:
        
        return {"status": "failed"}


def finish_writeback(db, t, user, result):
    status = result["status"]
    t.writeback_status = status
    if status == "success" and isinstance(result.get("expected"), dict):
        t.source_data = {**(t.source_data or {}), "expected": result["expected"]}
    t.writeback_message = {"success": "已回填商品资料", "unmatched": "原商品资料不存在，未自动创建，请运营核对后处理", "conflict": "原商品资料或报价币种有冲突，未覆盖；请核对资料后处理", "failed": "商品资料回填失败，审核和绩效已保留，可重试"}[status]
    touch(t)
    audit(db, t, user, "writeback", t.writeback_message, result=t.writeback_status)


def personal_summary(db, user_id):
    today = date.today()
    day_start = datetime.combine(today, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    month_start = day_start.replace(day=1)
    month_end = datetime(today.year + (today.month == 12), 1 if today.month == 12 else today.month + 1, 1)
    counts = dict(db.query(Task.status, func.count(Task.id)).filter(Task.assignee_id == user_id).group_by(Task.status).all())
    
    credits = db.query(Credit).filter(Credit.user_id == user_id, Credit.revoked_at.is_(None))
    return {
        "user_id": user_id, "today": today.isoformat(), "month": today.strftime("%Y-%m"),
        "counts": {state: counts.get(state, 0) for state in STATES},
        "approved_today": credits.filter(Credit.approved_at >= day_start, Credit.approved_at < day_end).count(),
        "approved_month": credits.filter(Credit.approved_at >= month_start, Credit.approved_at < month_end).count(),
    }


def performance(db, month):
    try:
        start = datetime.strptime(month, "%Y-%m")
        if start.strftime("%Y-%m") != month:
            raise ValueError()
    except ValueError:
        raise HTTPException(422, "月份格式应为 YYYY-MM")
    end = datetime(start.year + (start.month == 12), 1 if start.month == 12 else start.month + 1, 1)
    today = date.today()
    names = dict(db.query(User.id, User.full_name).all())
    rows = db.query(Credit).filter(Credit.approved_at >= start, Credit.approved_at < end).order_by(Credit.approved_at.desc()).all()
    ids = {u.id for u in acl.staff(db)} | {r.user_id for r in rows}
    summaries = {uid: {"user_id": uid, "name": names.get(uid, "历史员工"), "approved_today": 0, "approved_month": 0, "workload": 0, "pending_review": 0, "failed_month": 0} for uid in ids}
    daily = {}
    for c in rows:
        if c.revoked_at is None:
            summaries[c.user_id]["approved_month"] += 1
            key = (c.approved_at.date().isoformat(), c.user_id)
            daily[key] = daily.get(key, 0) + 1
    current_day = db.query(Credit.user_id, func.count(Credit.id)).filter(Credit.revoked_at.is_(None), Credit.approved_at >= datetime.combine(today, datetime.min.time())).group_by(Credit.user_id).all()
    for uid, count in current_day:
        if uid in summaries:
            summaries[uid]["approved_today"] = count
    for uid, state, count in db.query(Task.assignee_id, Task.status, func.count(Task.id)).filter(Task.assignee_id.is_not(None)).group_by(Task.assignee_id, Task.status):
        if uid not in summaries:
            summaries[uid] = {"user_id": uid, "name": names.get(uid, "历史员工"), "approved_today": 0, "approved_month": 0, "workload": 0, "pending_review": 0, "failed_month": 0}
        if state in {"assigned", "sourcing", "returned"}:
            summaries[uid]["workload"] += count
        if state == "pending_review":
            summaries[uid]["pending_review"] += count
    for uid, count in db.query(Task.assignee_id, func.count(Task.id)).filter(Task.status == "failed", Task.completed_at >= start, Task.completed_at < end).group_by(Task.assignee_id):
        if uid in summaries:
            summaries[uid]["failed_month"] = count
    items = sorted(summaries.values(), key=lambda x: (-x["approved_month"], x["name"]))
    return {"month": month, "items": items, "totals": {key: sum(x[key] for x in items) for key in ("approved_today", "approved_month", "workload", "pending_review", "failed_month")},
            "daily": [{"date": day, "user_id": uid, "approved_count": count} for (day, uid), count in sorted(daily.items())],
            "details": [{"sku": c.sku, "product_name": c.product_name, "user_id": c.user_id, "name": c.user_name, "approved_at": c.approved_at, "revoked_at": c.revoked_at, "task_id": c.task_id} for c in rows]}
