"""Submit verified native store approvals with a durable request UUID."""
from collections import Counter
from hashlib import sha256
from types import SimpleNamespace
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu
from sqlalchemy import func
from stores.models import Store
from . import acl, approval_archive, shop_form_fields as widgets, shop_form_transport as native, payment_form
from .expense_feishu import digest
from .approval_hub import FORMS
from .approval_reference import NATIVE_CODE
from .attachments import MAX_BYTES, validate_file
from .form_models import FormSubmission
from .identity_reconciliation import AMAZON_PLATFORMS
from .identity_match import normalized_name
from .models import StoreProfile
from .stop_link import DETAIL_ID, SITE_ID
from .topup_policy import mapped_uid

router = APIRouter()
DirectFlow = Literal["SHOP_APPLICATION", "SHOP_DISABLE", "PAYMENT"]
CONTACT = "widget17615563168150001"
NOT_CREATED = {"X-Approval-Attempt": "not-created"}
can_use_module = require_menu("store_lifecycle")


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_request_id: UUID
    department_id: str = Field(min_length=1, max_length=100)
    definition_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    values: dict[str, Any]
    confirmed: StrictBool
    node_approvers: dict[str, list[StrictInt]] = Field(default_factory=dict)


def enabled(flow=None):
    key = "expense_submission_enabled" if flow == "PAYMENT" else "native_approval_submission_enabled"
    return acl.settings().get(key) is True


@router.get("/approval-form-people")
def people(q: str = Query(min_length=1, max_length=60), db=Depends(get_db)):
    rows = db.query(User.id, User.full_name).filter(User.is_active.is_(True),
        User.full_name.contains(q.strip(), autoescape=True)).order_by(User.full_name, User.id).limit(20)
    return {"items": [{"id": uid, "name": name} for uid, name in rows] if q.strip() else []}


@router.get("/approval-forms/PAYMENT/entry")
def payment_entry(user=Depends(get_current_active_user)):
    return {"fields": payment_form.entry_fields(), "definition_hash": "", "actor": {"id": user.id, "name": user.full_name},
            "enabled": enabled("PAYMENT"), "approver_nodes": [], "departments": []}


@router.get("/approval-forms/{flow}/schema")
def schema(flow: DirectFlow, user=Depends(get_current_active_user), db=Depends(get_db)):
    actor = {"id": user.id, "name": user.full_name}
    operator = SimpleNamespace(username=user.username)
    db.rollback()
    access = native.transport.token()
    fields, fingerprint = payment_form.load_definition(access) if flow == "PAYMENT" else widgets.load_definition(flow, access)
    depts = widgets.departments(access, widgets.person(access, mapped_uid(operator)))
    return {"fields": fields, "definition_hash": fingerprint, "actor": actor, "enabled": enabled(flow),
            "approver_nodes": [{**payment_form.approver_node(), "required": False}] if flow == "PAYMENT" else [],
            "departments": [{"id": k, "name": v["name"]} for k, v in depts.items()]}


def selected_approvers(db, body):
    if set(body.node_approvers) - {payment_form.SELF_NODE}:
        raise HTTPException(422, "申请包含未核实的自选审批节点")
    selected = body.node_approvers.get(payment_form.SELF_NODE, [])
    if len(selected) > 20 or any(type(uid) is not int or uid <= 0 for uid in selected) or len(set(selected)) != len(selected):
        raise HTTPException(422, "请选择不重复的有效审批人，最多20人")
    names = dict(db.query(User.id, User.username).filter(User.id.in_(selected), User.is_active.is_(True)).all())
    if set(names) != set(selected):
        raise HTTPException(422, "所选审批人未启用，请重新选择")
    return names


@router.post("/approval-forms/PAYMENT/preview")
def preview_payment(body: Submission, db=Depends(get_db), user=Depends(get_current_active_user)):
    rows = payment_form.resolve_rows(db, user, body.values)
    operator = SimpleNamespace(username=user.username)
    db.rollback()
    access = native.transport.token()
    fields, fingerprint = payment_form.load_definition(access)
    if fingerprint != body.definition_hash:
        raise HTTPException(409, "飞书表单已变化，请重新打开核对")
    person = widgets.person(access, mapped_uid(operator))
    if body.department_id not in widgets.departments(access, person):
        raise HTTPException(409, "发起部门不属于当前员工")
    if not person.get("open_id"):
        raise HTTPException(409, "当前员工的飞书身份不完整")
    controls, _, total = payment_form.encode(fields, body.values, rows, [], preview=True)
    nodes = payment_form.preview_nodes(access, person["open_id"], body.department_id, controls)
    can_use_module(user, db)
    if not user.is_active or user.username != operator.username or payment_form.resolve_rows(db, user, body.values) != rows:
        raise HTTPException(409, "预览期间员工或店铺信息有变，请重新核对")
    return {"approver_nodes": nodes, "total_amount": total, "currency": "CNY"}


def scoped_shops(db, user, values):
    rows = values.get(DETAIL_ID)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20 or any(not isinstance(r, dict) or not isinstance(r.get(SITE_ID), str) for r in rows):
        raise HTTPException(422, "请逐行选择要申请停用的店铺")
    selected = {row[SITE_ID] for row in rows}
    shops = acl.visible_profiles_query(db, user).join(Store, Store.id == StoreProfile.portal_store_id).with_entities(
        StoreProfile.id, Store.name, Store.platform).filter(StoreProfile.id.in_(selected))
    allowed = {pid: name for pid, name, platform in shops if (platform or "").lower() in AMAZON_PLATFORMS}
    if set(allowed) != selected:
        raise HTTPException(404, "店铺不存在或不在当前账号的授权范围")
    counts = Counter(normalized_name(name) for (name,) in db.query(Store.name).filter(func.lower(Store.platform).in_(AMAZON_PLATFORMS)))
    if any(not name.strip() or counts[normalized_name(name)] != 1 for name in allowed.values()):
        raise HTTPException(409, "选中的店铺名称无法唯一确定，请核对正式店铺资料")
    return allowed


def select_contact(db, values):
    target = values.get(CONTACT)
    if type(target) is not int:
        raise HTTPException(422, "请选择提需负责人")
    name = db.query(User.username).filter_by(id=target, is_active=True).scalar()
    if not name:
        raise HTTPException(422, "所选负责人未启用")
    return target, SimpleNamespace(username=name)


def read_files(files):
    if len(files) > 20:
        raise HTTPException(422, "每单最多上传20份文件")
    total, saved = 0, []
    for upload in files:
        data = upload.file.read(min(MAX_BYTES, 30 * 1024 * 1024 - total) + 1)
        total += len(data)
        if total > 30 * 1024 * 1024:
            raise HTTPException(422, "所有附件合计不得超过30MB")
        name, mime = validate_file(upload.filename, data)
        saved.append(SimpleNamespace(name=name, mime=mime, data=data))
    return saved


def receipt(row):
    if row.rejected:
        raise HTTPException(422, "飞书已明确拒绝创建这张单，请重新核对表单后提交", headers=NOT_CREATED)
    return {"request_id": row.id, "status": "SUBMITTED" if row.instance_code else "UNKNOWN", "instance_code": row.instance_code}


def existing(db, rid, owner, digest=None, *, lock=False):
    row = db.query(FormSubmission).filter_by(id=rid).populate_existing().with_for_update().first() if lock else db.get(FormSubmission, rid)
    if row and row.owner_id != owner:
        raise HTTPException(404, "申请不存在或不可访问")
    if row and digest and row.input_hash != digest:
        raise HTTPException(409, "本次请求已锁定，请原样核实提交结果")
    return row


def native_code(value):
    return isinstance(value, str) and NATIVE_CODE.fullmatch(value) and not value.isdigit()


@router.get("/approval-form-submissions/{request_id}")
def recover(request_id: UUID, db=Depends(get_db), user=Depends(get_current_active_user)):
    owner, operator = user.id, SimpleNamespace(username=user.username)
    rid = str(request_id)
    row = existing(db, rid, owner)
    if not row:
        raise HTTPException(404, "尚未找到该请求，重试时请沿用原请求号")
    if row.instance_code or row.rejected:
        return receipt(row)
    context = row.context or {}
    native_uuid, code = row.native_uuid, context.get("approval_code") or FORMS[row.flow][1]
    db.rollback()
    uid = mapped_uid(operator)
    data = native.transport.recover(native.transport.token(), native_uuid)
    if (not isinstance(data, dict) or data.get("approval_code") != code or data.get("user_id") != uid
            or context.get("user_id", uid) != uid or not native_code(data.get("instance_code"))):
        raise HTTPException(409, "尚未核实该请求的飞书回执")
    can_use_module(user, db)
    if not user.is_active or user.username != operator.username:
        raise HTTPException(409, "核实期间员工身份有变，请重新核对")
    row = existing(db, rid, owner, lock=True)
    if row.instance_code and row.instance_code != data["instance_code"]:
        raise HTTPException(409, "同一请求返回了不同的飞书实例，请核对原请求")
    row.instance_code = data["instance_code"]
    if row.flow == "PAYMENT":
        payment_form.link_receipt(db, row, data)
    approval_archive.bind_instance(db, "form_submission", row.id, row.instance_code, raw_data=data)
    db.commit()
    return receipt(row)


def prepare(db, user, flow, body, files):
    if not enabled(flow) or not body.confirmed:
        raise HTTPException(409, "提交尚未启用或未确认本次申请")
    operator = SimpleNamespace(username=user.username)
    contact = select_contact(db, body.values) if flow == "SHOP_APPLICATION" else None
    shops = scoped_shops(db, user, body.values) if flow == "SHOP_DISABLE" else {}
    payment_rows = payment_form.resolve_rows(db, user, body.values) if flow == "PAYMENT" else []
    approver_names = selected_approvers(db, body) if flow == "PAYMENT" else {}
    if flow != "PAYMENT" and body.node_approvers:
        raise HTTPException(422, "此流程不支持自选审批人")
    db.rollback()
    uid = mapped_uid(operator)
    access = native.transport.token()
    fields, fingerprint = payment_form.load_definition(access) if flow == "PAYMENT" else widgets.load_definition(flow, access)
    if fingerprint != body.definition_hash:
        raise HTTPException(409, "飞书表单已变化，请重新打开核对")
    employee = widgets.person(access, uid)
    depts = widgets.departments(access, employee)
    if body.department_id not in depts:
        raise HTTPException(409, "发起部门不属于当前员工")
    contacts = {}
    if contact:
        cid, co = contact
        person = employee if co.username == operator.username else widgets.person(access, mapped_uid(co))
        if not person.get("open_id"):
            raise HTTPException(409, "提需负责人的飞书身份不完整")
        contacts[cid] = person
    context, node_approvers = {}, []
    if flow == "PAYMENT":
        controls, refs, _ = payment_form.encode(fields, body.values, payment_rows, files)
        preview_controls, _, _ = payment_form.encode(fields, body.values, payment_rows, [], preview=True)
        if not employee.get("open_id"):
            raise HTTPException(409, "当前员工的飞书身份不完整")
        nodes = payment_form.preview_nodes(access, employee["open_id"], body.department_id, preview_controls)
        if {node["id"] for node in nodes} != {key for key, values in body.node_approvers.items() if values}:
            raise HTTPException(409, "审批分支或自选审批人有变，请重新预览并选择审批人")
        if nodes:
            identities = [widgets.person(access, mapped_uid(SimpleNamespace(username=name)))["user_id"] for name in approver_names.values()]
            if len(set(identities)) != len(identities):
                raise HTTPException(409, "审批人飞书身份重复，请核对员工资料")
            node_approvers = [{"key": payment_form.SELF_NODE, "value": identities}]
        context = {"approval_code": FORMS[flow][1], "user_id": uid, "rows": payment_rows}
    else:
        controls, refs = widgets.encode_fields(fields, body.values, depts=depts, contacts=contacts, shops=shops, files=files)
    codes = {i: native.upload(access, files[i], kind) for i, kind in refs.items()}
    widgets.apply_file_codes(controls, codes)
    can_use_module(user, db)
    if not user.is_active or user.username != operator.username or (flow == "SHOP_DISABLE" and scoped_shops(db, user, body.values) != shops):
        raise HTTPException(409, "提交期间员工或店铺信息有变，请重新核对")
    if contact and select_contact(db, body.values)[1].username != contact[1].username:
        raise HTTPException(409, "提交期间负责人信息有变，请重新核对")
    if flow == "PAYMENT" and (payment_form.resolve_rows(db, user, body.values) != payment_rows or selected_approvers(db, body) != approver_names):
        raise HTTPException(409, "提交期间店铺或审批人信息有变，请重新核对")
    snapshot = {"fields": fields, "controls": controls, "definition_hash": fingerprint,
                "departments": [{"id": key, "name": value["name"]} for key, value in depts.items()],
                "actor": {"id": user.id, "name": user.full_name or user.username},
                "node_approvers": node_approvers}
    return access, uid, controls, context, node_approvers, snapshot


@router.post("/approval-forms/{flow}/submit")
def submit(flow: DirectFlow, payload: str = Form(..., max_length=120000), files: list[UploadFile] = File(default=[]),
           db=Depends(get_db), user=Depends(get_current_active_user)):
    try:
        body = Submission.model_validate_json(payload)
        saved = read_files(files)
    except ValidationError:
        raise HTTPException(422, "申请内容格式无效", headers=NOT_CREATED) from None
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NOT_CREATED}
        raise
    owner, rid, operator_name = user.id, str(body.client_request_id), user.username
    signed_body = body.model_dump(mode="json")
    if flow != "PAYMENT" and not body.node_approvers:
        
        signed_body.pop("node_approvers")
    signature = digest([flow, signed_body, [[f.name, sha256(f.data).hexdigest()] for f in saved]])
    prior = existing(db, rid, owner, signature)
    if prior:
        return receipt(prior)
    try:
        access, uid, controls, context, node_approvers, snapshot = prepare(db, user, flow, body, saved)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **NOT_CREATED}
        raise
    row = FormSubmission(id=rid, owner_id=owner, flow=flow, input_hash=signature, context=context)
    db.add(row)
    try:
        db.flush()
        approval_archive.save_submission(db, object_type="form_submission", object_id=row.id,
            flow=flow, owner_id=owner, approval_code=FORMS[flow][1], native_uuid=row.native_uuid,
            feishu_user_id=uid, department_id=body.department_id,
            input_payload=body.model_dump(mode="json"), form_snapshot=snapshot, files=saved)
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = existing(db, rid, owner, signature)
        if prior:
            return receipt(prior)
        raise HTTPException(503, "申请留存失败，尚未发起审批，请稍后重试", headers=NOT_CREATED) from None
    except HTTPException as exc:
        db.rollback()
        exc.headers = {**(exc.headers or {}), **NOT_CREATED}
        raise
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "申请留存失败，尚未发起审批，请稍后重试", headers=NOT_CREATED) from None
    native_uuid = row.native_uuid
    db.rollback()
    
    try:
        result = native.create(access, flow, uid, body.department_id, native_uuid, controls, node_approvers)
    except native.CreateRejected:
        row = existing(db, rid, owner, lock=True)
        if not row.instance_code:
            row.rejected = True
        db.commit()
        return receipt(row)
    except HTTPException:
        result = {}
    row = existing(db, rid, owner, lock=True)
    if isinstance(result, dict) and native_code(result.get("instance_code")):
        if row.instance_code and row.instance_code != result["instance_code"]:
            raise HTTPException(409, "同一请求返回了不同的飞书实例，请核对原请求")
        row.instance_code = result["instance_code"]
        if flow == "PAYMENT":
            payment_form.link_receipt(db, row)
        approval_archive.bind_instance(db, "form_submission", row.id, row.instance_code)
        db.commit()
    if flow == "PAYMENT":
        can_use_module(user, db)
        if not user.is_active or user.username != operator_name:
            raise HTTPException(409, "申请已保留，当前员工身份有变，请由原申请人核实回执")
    return receipt(row)
