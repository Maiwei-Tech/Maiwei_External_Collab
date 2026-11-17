from uuid import uuid4
from types import SimpleNamespace

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func, case, or_
from sqlalchemy.orm import Session, selectinload
from auth.dependencies import get_current_active_user
from database import get_db
from .acl import get_profile, has_capability, load_request_duties, require_capability, visible_profile_ids
from .expense_models import ApprovalLink, Attachment, ExpenseRequest, PaymentRow
from .form_models import FormSubmission
from .expense_schemas import ExpenseInput, ExpenseEdit, Version, Submit, Resubmit, LinkInput, LinkInstance
from . import expenses as service
from . import expense_feishu as fs
from . import approval_sync as sync
from . import payment_link, stop_link
from .attachments import save_file

router = APIRouter()


@router.get("/expense-categories")
def categories(shop: str | None = None, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if shop:
        get_profile(db, user, shop)
    items = []
    for c in service.categories():
        enabled = bool(service.settings().get("expense_submission_enabled") and c.get("enabled") and c.get("approval_code") and c.get("field_mapping"))
        reason = None if enabled else c.get("reason", "费用表单尚未完成联调，可先保存草稿")
        draft_allowed = c.get("draft_allowed", True)
        try:
            fields = service.field_metadata(c, user, db)
            mapping = fs.mappings(c) if c.get("field_mapping") else []
            if fs.approver_node(c) and not any(f["key"] == fs.APPROVER_FIELD for f in fields):
                enabled, reason = False, service.unavailable_approver_reason(c)
        except HTTPException as exc:
            fields, mapping, enabled, draft_allowed, reason = [], [], False, False, exc.detail
        if shop and enabled and service.uses_directory_topup(c):
            applicant = SimpleNamespace(username=user.username)
            db.rollback()
            try:
                _, departments = service.topup_departments(applicant)
                if len(departments) > 1:
                    fields.append({"key": service.TOPUP_DEPARTMENT_FIELD, "label": "飞书发起部门", "type": "radioV2",
                                   "required": True, "max_length": 128,
                                   "options": [{"label": dept["name"], "value": key} for key, dept in departments.items()]})
            except HTTPException as exc:
                enabled, reason = False, exc.detail
        items.append({k: c.get(k) for k in ("id", "label", "currencies", "fields", "version", "required_attachments")} | {
            "enabled": enabled, "draft_allowed": draft_allowed, "fields": fields,
            "form_structure": {"uses_department": any(f["type"] == "department" for f in fs.leaves(mapping)),
                               "uses_single_row_detail": any(f["type"] == "fieldList" for f in mapping)},
            "max_size": 10 * 1024 * 1024, "max_count": 5,
            "allowed_extensions": ["pdf", "jpg", "jpeg", "png", "xlsx"],
            "reason": reason})
    return {"items": items, "capabilities": {"can_submit": any(c["enabled"] for c in items),
            "reason": None if any(c["enabled"] for c in items) else "正式费用审批尚未启用"}}


@router.post("/expenses")
def create(body: ExpenseInput, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return service.output(db, user, service.create_draft(db, user, body))


@router.get("/expenses")
def listing(shop: str | None = None, scope: str = Query("mine", pattern="^(mine|authorized)$"),
            status: str | None = None, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    ids = visible_profile_ids(db, user)
    if shop:
        ids = [get_profile(db, user, shop).id]
    query = db.query(ExpenseRequest).filter(ExpenseRequest.profile_id.in_(ids), ExpenseRequest.deleted.is_(False))
    if scope == "authorized" and not has_capability(user, "finance"):
        raise HTTPException(403, "读取他人申请金额需要财务职责")
    if scope == "mine":
        query = query.filter(ExpenseRequest.applicant_id == user.id)
    if status:
        query = query.filter(ExpenseRequest.submit_status == status)
    total = query.count()
    totals = expense_totals(query)
    rows = query.order_by(ExpenseRequest.created_at.desc(), ExpenseRequest.id).offset((page - 1) * size).limit(size).all()
    return {"items": [service.output(db, user, row) for row in rows], "total": total, "page": page, "size": size, "totals": totals,
            "capabilities": {"can_view_authorized": has_capability(user, "finance"),
                             "configure": has_capability(user, "configure")}}


def expense_totals(query):
    """Same ACL/filter as the list, across all pages; never add different currencies."""
    model = ExpenseRequest
    rows = query.with_entities(
        model.currency, func.count(model.id), func.sum(model.amount),
        func.sum(case((model.approval_status == "APPROVED", model.amount), else_=0)),
        func.sum(case(((model.submit_status == "SUBMITTED") & (model.approval_status == "PENDING"), model.amount), else_=0)),
        func.sum(case((model.submit_status.in_(service.UNCONFIRMED), model.amount), else_=0)),
    ).group_by(model.currency).order_by(model.currency).all()
    return [{"currency": currency, "request_count": count, "requested_amount": str(amount),
             "approved_amount": str(approved), "pending_amount": str(pending), "unconfirmed_amount": str(unknown)}
            for currency, count, amount, approved, pending, unknown in rows]


@router.get("/expenses/{expense_id}")
def get(expense_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return service.output(db, user, service.expense_for(db, user, expense_id))


@router.patch("/expenses/{expense_id}")
def edit(expense_id: str, body: ExpenseEdit, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    return service.output(db, user, service.edit_draft(db, user, row, body))


@router.delete("/expenses/{expense_id}")
def delete(expense_id: str, version: int = Query(..., ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    service.ensure_editable(row, version)
    row.deleted = True
    service.invalidate(row)
    service.commit(db)
    return {"id": row.id, "deleted": True}


@router.post("/expenses/{expense_id}/attachments")
async def attach(expense_id: str, version: int = Form(...), file: UploadFile = File(...),
                 user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    await save_file(db, user, "expense", row.id, version, file)
    service.invalidate(row)
    service.commit(db)
    return service.output(db, user, row)


@router.delete("/expenses/{expense_id}/attachments/{attachment_id}")
def remove_attachment(expense_id: str, attachment_id: str, version: int = Query(..., ge=1),
                      user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    service.ensure_editable(row, version)
    item = db.query(Attachment).filter_by(id=attachment_id, object_type="expense", object_id=row.id).first()
    if item is None:
        raise HTTPException(404, "附件不存在")
    db.delete(item)
    service.invalidate(row)
    service.commit(db)
    return service.output(db, user, row)


@router.post("/expenses/{expense_id}/preview")
def preview(expense_id: str, body: Version, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    return service.build_preview(db, user, row, body.version)


@router.post("/expenses/{expense_id}/submit")
def submit(expense_id: str, body: Submit, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    return service.output(db, user, service.execute(db, user, row, body))


@router.post("/expenses/{expense_id}/recover")
@router.post("/expenses/{expense_id}/refresh")
def recover(expense_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id)
    row = db.query(ExpenseRequest).filter_by(id=row.id).with_for_update().populate_existing().one()
    return service.output(db, user, service.recover(db, row, rate_limit=True))


@router.post("/expenses/{expense_id}/resubmit-draft")
def resubmit(expense_id: str, body: Resubmit, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    row = service.expense_for(db, user, expense_id, edit=True)
    if row.submit_status != "CREATE_REJECTED" and row.approval_status not in {"REJECTED", "CANCELED"}:
        raise HTTPException(409, "仅已核实的驳回、撤回或明确创建失败可复制修改重提")
    data = ExpenseInput(client_request_id=uuid4(), shop=row.profile_id, category=row.category,
                        amount=row.amount, currency=row.currency, reason=row.reason, extended_fields=row.extended_fields)
    new = service.create_draft(db, user, data, previous_id=row.id, resubmit_reason=body.reason)
    return service.output(db, user, new)


@router.get("/shops/{shop_id}/approval-links")
def approval_links(shop_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    get_profile(db, user, shop_id)
    own_instances = db.query(FormSubmission.instance_code).filter_by(owner_id=user.id, flow='PAYMENT')
    query = db.query(ApprovalLink).filter_by(profile_id=shop_id).options(selectinload(ApprovalLink.payment_rows))
    if not has_capability(user, "finance"):
        query = query.filter(or_(ApprovalLink.flow_type.notin_(("EXPENSE", "PAYMENT")),
            (ApprovalLink.flow_type == 'PAYMENT') & ApprovalLink.instance_code.in_(own_instances)))
    rows = query.order_by(ApprovalLink.synced_at.desc()).limit(100).all()
    own = {code for (code,) in own_instances if code}
    return {"items": [sync.link_output(r, can_refresh=has_capability(user, "manage") or
                        (r.flow_type == 'PAYMENT' and r.instance_code in own)) for r in rows]}


@router.post("/shops/{shop_id}/approval-links/{link_id}/refresh")
def refresh_approval_link(shop_id: str, link_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    get_profile(db, user, shop_id)
    row = db.query(ApprovalLink).filter_by(id=link_id, profile_id=shop_id).with_for_update().first()
    own_payment = row is not None and row.flow_type == 'PAYMENT' and payment_link.own_submission(db, user, row.instance_code)
    if row is None or (row.flow_type in ("EXPENSE", "PAYMENT") and not (has_capability(user, "finance") or own_payment)):
        raise HTTPException(404, "审批关联不存在或无权访问")
    if not has_capability(user, "manage") and not own_payment:
        raise HTTPException(403, "核实历史审批需要店铺管理职责")
    updated = sync.refresh_link(db, row)
    if updated.flow_type == 'PAYMENT':
        load_request_duties(user, db)
        get_profile(db, user, shop_id)
        if not (payment_link.own_submission(db, user, updated.instance_code) or
                (has_capability(user, 'finance') and has_capability(user, 'manage'))):
            raise HTTPException(404, '审批关联不存在或无权访问')
    return sync.link_output(updated, can_refresh=True)


def _link_instance(reference, flow_type, user):
    allowed = service.settings().get("approval_link_codes", {}).get(flow_type, [])
    if flow_type == 'PAYMENT':
        allowed = payment_link.APPROVAL_CODES
    if not isinstance(allowed, (list, tuple)) or not allowed:
        raise HTTPException(409, "该类历史审批尚未配置已核验的流程编码")
    from .approval_reference import resolve
    access = fs.transport.token()
    instance_code = resolve(reference, user, access)
    data = fs.detail(access, instance_code)
    if not isinstance(data, dict) or data.get("instance_code") != instance_code or data.get("approval_code") not in allowed:
        raise HTTPException(409, "原审批未核实或不属于此流程类型")
    if data['approval_code'] in payment_link.APPROVAL_CODES and flow_type != 'PAYMENT':
        raise HTTPException(409, '付款申请须通过付款明细核对店铺归属')
    return data


@router.post('/shops/{shop_id}/approval-links/stop-rows')
def preview_stop_rows(shop_id: str, body: LinkInstance, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    profile = get_profile(db, user, shop_id)
    if not has_capability(user, 'manage'):
        raise HTTPException(403, '核实停用明细需要店铺管理职责')
    return stop_link.preview(profile, user, _link_instance(body.instance_code, 'SHOP_DISABLE', user))


def _payment_source(db, shop_id, user, reference, *, lock=False):
    get_profile(db, user, shop_id)
    require_capability(user, 'manage')
    require_capability(user, 'finance')
    operator = SimpleNamespace(username=user.username)
    db.rollback()  
    data = _link_instance(reference, 'PAYMENT', operator)
    load_request_duties(user, db)
    require_capability(user, 'manage')
    require_capability(user, 'finance')
    profile = get_profile(db, user, shop_id, lock=lock)
    site = payment_link.official_site(db, profile)
    return profile, data, payment_link.matching_rows(data, site)


@router.post('/shops/{shop_id}/approval-links/payment-rows')
def preview_payment_rows(shop_id: str, body: LinkInstance, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    profile, data, rows = _payment_source(db, shop_id, user, body.instance_code)
    return payment_link.preview(profile, user, data, rows)


def _link_payment(db, shop_id, user, body):
    profile, data, rows = _payment_source(db, shop_id, user, body.instance_code, lock=True)
    payment_link.verify(profile, user, data, rows, body.selection_token)
    code = data['instance_code']
    old = db.query(ApprovalLink).filter_by(profile_id=shop_id, instance_code=code).first()
    if old:
        if old.flow_type != 'PAYMENT' or payment_link.output(old) != rows:
            raise HTTPException(409, '该审批已有关联，保留已核实的原始明细')
        return sync.link_output(old, can_refresh=True)
    row = ApprovalLink(profile_id=shop_id, instance_code=code, approval_code=data['approval_code'],
                       flow_type='PAYMENT', status='UNKNOWN', linked_by=user.id, allocation_note=body.allocation_note)
    row.payment_rows = [PaymentRow(instance_code=code, **item) for item in rows]
    db.add(row)
    sync.merge_status(row, data, status_field='status')
    service.commit(db)
    return sync.link_output(row, can_refresh=True)


@router.post("/shops/{shop_id}/approval-links")
def link_approval(shop_id: str, body: LinkInput, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if body.flow_type == 'PAYMENT':
        return _link_payment(db, shop_id, user, body)
    get_profile(db, user, shop_id)
    if not has_capability(user, "manage"):
        raise HTTPException(403, "关联历史审批需要店铺管理职责")
    if body.flow_type == "EXPENSE" and not has_capability(user, "finance"):
        raise HTTPException(403, "关联费用审批还需要财务职责")
    if body.selection_token and body.flow_type != 'SHOP_DISABLE':
        raise HTTPException(422, '只有停用审批可指定停用明细行')
    data = _link_instance(body.instance_code, body.flow_type, user)
    instance_code = data['instance_code']
    
    profile = get_profile(db, user, shop_id, lock=True)
    old = db.query(ApprovalLink).filter_by(profile_id=shop_id, instance_code=instance_code).first()
    if old:
        if old.flow_type in ("EXPENSE", "PAYMENT") and not has_capability(user, "finance"):
            raise HTTPException(404, "审批关联不存在或无权访问")
        if old.flow_type != body.flow_type:
            raise HTTPException(409, "原审批已按其他流程类型关联，不能覆盖历史分类")
        if body.flow_type != 'SHOP_DISABLE' or not body.selection_token:
            return sync.link_output(old, can_refresh=True)
    selected = None
    if body.flow_type == 'SHOP_DISABLE':
        selected = stop_link.verify(profile, user, data, body.selection_token)
        if old and old.stop_row_number is not None:
            if old.stop_row_number != selected['row_number'] or old.stop_source_fingerprint != selected['source_fingerprint']:
                raise HTTPException(409, '该档案已冻结不同的停用行或源版本，不能覆盖原关联')
            return sync.link_output(old, can_refresh=True)
        if old:
            raise HTTPException(409, '该档案已保留旧版审批关联，不能覆盖原始归属记录')
    row = ApprovalLink(profile_id=shop_id, instance_code=instance_code, approval_code=data["approval_code"],
                       flow_type=body.flow_type, status="UNKNOWN",
                       linked_by=user.id, allocation_note=body.allocation_note)
    if selected:
        row.stop_row_number, row.stop_site_text = selected['row_number'], selected['site_text']
        row.stop_platform, row.stop_source_fingerprint = selected['platform'], selected['source_fingerprint']
    db.add(row)
    sync.merge_link(row, data)
    service.commit(db)
    return sync.link_output(row, can_refresh=True)
