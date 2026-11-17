"""Draft → frozen preview → one explicit creation attempt → original-result recovery."""
from datetime import timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import secrets
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from auth.models import User
from config import config
from .acl import get_profile, has_capability, visible_profile_ids
from .expense_models import Attachment, ExpenseRequest, now
from . import expense_feishu as fs
from . import approval_sync as sync
from . import topup_policy
from .expense_schemas import ApproverOption, ExpenseFieldConfig
from pydantic import ValidationError

DRAFT_STATES = {"DRAFT", "READY"}
UNCONFIRMED = {"UNKNOWN", "SUBMITTING"}
TERMINAL = {"APPROVED", "REJECTED", "CANCELED", "DELETED"}
TOPUP_APPROVER_NAME = "演示人员018"
TOPUP_DEPARTMENT_FIELD = "approval_department"
DEFAULT_CATEGORY = {"id": "CREDIT_CARD_TOPUP", "label": "亚马逊跨境店铺信用卡额度充值",
                    "enabled": False, "draft_allowed": True, "version": 2,
                    "currencies": ["USD"], "required_attachments": True,
                    "fields": [{"key": "expected_recharge_date", "label": "预计充值日期",
                                "type": "date", "required": True, "max_length": 10}],
                    "reason": "已核对充值表单，正式提交尚未启用，可先保存草稿"}


def settings():
    return config.get("store_lifecycle", {}) or {}


def categories():
    configured = settings().get("expense_categories")
    return configured if isinstance(configured, list) else [dict(DEFAULT_CATEGORY)]


def category_for(key, *, submit=False):
    category = next((c for c in categories() if c.get("id") == key), None)
    if not category or not category.get("draft_allowed", True):
        raise HTTPException(422, "费用类别未开通")
    if submit and not (settings().get("expense_submission_enabled") and category.get("enabled")
                       and category.get("approval_code") and category.get("field_mapping")):
        raise HTTPException(409, "该费用类别尚未完成审批联调，草稿已保留")
    return category


def uses_directory_topup(category):
    return category.get("approval_code") == fs.TOPUP_CODE and category.get("version") == 3


def approver_choices(category, user, db=None, *, lock=False):
    node = fs.approver_node(category)
    if not node:
        return []
    if uses_directory_topup(category):
        if db is None:
            return []
        people = db.query(User.id, User.full_name).filter(
            User.is_active.is_(True), User.full_name == TOPUP_APPROVER_NAME).limit(2).all()
        if len(people) != 1 or people[0].id == user.id:
            return []
        person = people[0]
        return [{"key": str(person.id), "label": person.full_name, "portal_approver_id": person.id}]
    if db is not None and category.get("approval_code") == fs.TOPUP_CODE:
        routes = topup_policy.routes_for(db, user, lock=lock)
        if routes is not None:
            return routes
    config_by_user = settings().get("operator_approvers", {})
    config_by_node = config_by_user.get(str(user.id), {}) if isinstance(config_by_user, dict) else None
    raw = config_by_node.get(node, []) if isinstance(config_by_node, dict) else None
    if not isinstance(raw, list) or len(raw) > 100:
        raise HTTPException(409, "申请人审批人名单未核验")
    try:
        choices = [ApproverOption.model_validate(item).model_dump() for item in raw]
    except ValidationError:
        raise HTTPException(409, "申请人审批人名单或飞书user_id格式未核验") from None
    for key in ("key", "label", "user_id"):
        if len({item[key] for item in choices}) != len(choices):
            raise HTTPException(409, "申请人审批人选项存在重复配置")
    return choices


def select_approver(category, user, extended, db, *, lock=False):
    node = fs.approver_node(category)
    if not node:
        return None, None
    choices = approver_choices(category, user, db, lock=lock)
    if not choices:
        raise HTTPException(409, "当前申请人的审批人名单尚未核验，可保存草稿")
    selected = next((item for item in choices if item["key"] == extended.get(fs.APPROVER_FIELD)), None)
    if not selected:
        raise HTTPException(422, "请从当前申请人的名单中明确选择审批人")
    if "portal_approver_id" in selected:
        person = db.get(User, selected["portal_approver_id"], populate_existing=True)
        if not person or not person.is_active or (uses_directory_topup(category) and person.full_name != TOPUP_APPROVER_NAME):
            raise HTTPException(409, "审批人资料已变化，请重新核对")
        selected = {**selected, "user_id": topup_policy.mapped_uid(person)}
    return {"node_id": node, **selected}, fs.digest(choices)


def field_metadata(category, user=None, db=None):
    raw = category.get("fields", [])
    if not isinstance(raw, list) or len(raw) > 30:
        raise HTTPException(409, "费用扩展字段配置尚未核验")
    try:
        fields = [ExpenseFieldConfig.model_validate(f).model_dump() for f in raw]
    except ValidationError:
        raise HTTPException(409, "费用扩展字段配置含未支持类型或约束") from None
    if len({f["key"] for f in fields}) != len(fields):
        raise HTTPException(409, "费用扩展字段配置存在重复编号")
    if any(f["key"] in {fs.APPROVER_FIELD, TOPUP_DEPARTMENT_FIELD} for f in fields):
        raise HTTPException(409, "审批人须使用申请人专属白名单，不可作为普通扩展字段配置")
    for f in fields:
        options = f["options"]
        if len({o["value"] for o in options}) != len(options):
            raise HTTPException(409, "费用扩展选项存在重复值")
        if options and f["type"] == "input":
            f["type"] = "radioV2"
        if (f["type"] == "radioV2") != bool(options):
            raise HTTPException(409, "费用单选字段必须配置明确选项")
    if user and fs.approver_node(category):
        options = [{"label": (f'{o["team_name"]} · {o["label"]}' if "team_name" in o else o["label"]),
                    "value": o["key"]} for o in approver_choices(category, user, db)]
        if options:
            fields.append({"key": fs.APPROVER_FIELD, "label": "审批人", "type": "radioV2", "required": True,
                           "max_length": 64, "options": options})
    return fields


def validate_input(data, category, user=None, db=None):
    currency = data["currency"]
    if currency not in category.get("currencies", []):
        raise HTTPException(422, "此费用类别不支持所选币种")
    precision = int(category.get("currency_precision", {}).get(currency, 0 if currency == "JPY" else 2))
    if precision not in range(5) or Decimal(data["amount"]).quantize(Decimal(10) ** -precision) != Decimal(data["amount"]):
        raise HTTPException(422, "金额小数位超出币种允许范围")
    fields = {f["key"]: f for f in field_metadata(category, user, db)}
    if uses_directory_topup(category):
        fields[TOPUP_DEPARTMENT_FIELD] = {"label": "飞书发起部门", "type": "input", "max_length": 128}
    extended = data.get("extended_fields", {})
    if set(extended) - fields.keys() or len(str(extended)) > 16000:
        raise HTTPException(422, "扩展字段不属于当前费用表单")
    for key, field in fields.items():
        value = extended.get(key)
        if field.get("required") and value in (None, "", []):
            raise HTTPException(422, "请填写" + field.get("label", key))
        if value is not None and (not isinstance(value, str) or len(value) > int(field.get("max_length", 500))):
            raise HTTPException(422, "费用扩展字段格式不正确")
        if value and field["type"] == "number":
            fs.numeric_value(value)
        if value and field["type"] == "date":
            fs.calendar_date(value)
        if value and field.get("options") and value not in {o["value"] for o in field["options"]}:
            raise HTTPException(422, "费用扩展选项不正确")


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "记录已有并发修改或回执冲突，请读取原记录") from None


def expense_for(db, user, expense_id, *, edit=False):
    row = db.get(ExpenseRequest, expense_id)
    if row is None or row.deleted:
        raise HTTPException(404, "申请不存在或无权访问")
    get_profile(db, user, row.profile_id, lock=edit)
    if row.applicant_id != user.id and not has_capability(user, "finance"):
        raise HTTPException(404, "申请不存在或无权访问")
    if edit:
        if row.applicant_id != user.id:
            raise HTTPException(403, "仅原申请人可修改或发起申请")
        row = db.query(ExpenseRequest).filter_by(id=expense_id).with_for_update().populate_existing().one()
    return row


def files_for(db, row, *, payload=False):
    query = db.query(Attachment).filter_by(object_type="expense", object_id=row.id)
    if not payload:
        query = query.options(defer(Attachment.data))
    return query.order_by(Attachment.created_at, Attachment.id).all()


def file_info(a):
    return {"id": a.id, "name": a.name, "size": a.size, "mime": a.mime, "sha256": a.sha256}


def output(db, user, row):
    profile = get_profile(db, user, row.profile_id)
    category = next((c for c in categories() if c.get("id") == row.category), {})
    enabled = bool(settings().get("expense_submission_enabled") and category.get("enabled")
                   and category.get("approval_code") and category.get("field_mapping"))
    owner = row.applicant_id == user.id
    editable = owner and row.submit_status in DRAFT_STATES and row.attempted_at is None
    approver_name = ((row.form_snapshot or {}).get("selected_approver") or {}).get("label")
    reason = None if enabled else "审批尚未启用或费用表单尚未适配"
    if editable:
        try:
            if fs.approver_node(category) and not approver_choices(category, user, db):
                enabled, reason = False, unavailable_approver_reason(category)
        except HTTPException as exc:
            enabled, reason = False, exc.detail
    return {"id": row.id, "shop_id": row.profile_id, "shop_name": profile.name,
            "category": row.category, "category_label": row.category_label,
            "amount": str(row.amount), "currency": row.currency, "reason": row.reason,
            "extended_fields": row.extended_fields, "applicant_id": row.applicant_id,
            "applicant_name": row.applicant_name, "approver_name": approver_name, "version": row.version,
            "submit_status": row.submit_status, "approval_status": row.approval_status,
            "instance_code": row.instance_code,
            "attachments": [file_info(f) for f in files_for(db, row)],
            "next_action": "RECOVER" if row.submit_status in UNCONFIRMED else ("PREVIEW" if editable else "VIEW"),
            "capabilities": {"can_edit": editable, "can_submit": editable and enabled,
                             "can_recover": row.submit_status in UNCONFIRMED,
                             "can_refresh": row.submit_status in UNCONFIRMED | {"SUBMITTED"},
                             "can_resubmit": owner and (row.submit_status == "CREATE_REJECTED" or row.approval_status in {"REJECTED", "CANCELED"}),
                             "reason": reason},
            "result_note": (row.result or {}).get("note"), "previous_id": row.previous_id,
            "created_at": row.created_at, "updated_at": row.updated_at,
            **sync.metadata(row)}


def create_draft(db, user, body, *, previous_id=None, resubmit_reason=None):
    data = body.model_dump(mode="json")
    profile = get_profile(db, user, str(body.shop), lock=True)
    cat = category_for(body.category)
    if previous_id:
        
        
        data["extended_fields"].pop(fs.APPROVER_FIELD, None)
    else:
        validate_input(data, cat, user, db)
    fingerprint = fs.digest(data)
    old = db.query(ExpenseRequest).filter_by(applicant_id=user.id, client_request_id=str(body.client_request_id)).first()
    if old:
        if old.input_hash != fingerprint or old.deleted:
            raise HTTPException(409, "同一请求编号的内容已变化，请使用新草稿请求编号")
        return old
    row = ExpenseRequest(profile_id=profile.id, applicant_id=user.id,
                         applicant_name=user.full_name or user.username,
                         client_request_id=str(body.client_request_id), input_hash=fingerprint,
                         category=body.category, category_label=cat["label"], category_version=cat.get("version", 1),
                         amount=body.amount, currency=body.currency, reason=body.reason,
                         extended_fields=data["extended_fields"], previous_id=previous_id, resubmit_reason=resubmit_reason)
    db.add(row)
    commit(db)
    return row


def ensure_editable(row, version):
    if row.version != version:
        raise HTTPException(409, "记录已变化，请读取最新版本后重新确认")
    if row.submit_status not in DRAFT_STATES or row.attempted_at is not None:
        raise HTTPException(409, "已尝试提交的申请保持留档，不能覆盖")


def invalidate(row):
    row.version += 1
    row.submit_status = "DRAFT"
    row.form_snapshot = {}
    row.preview_hash = None
    row.preview_expires_at = None
    row.updated_at = now()


def edit_draft(db, user, row, body):
    ensure_editable(row, body.version)
    updates = body.model_dump(exclude={"version"}, exclude_unset=True)
    if any(value is None for value in updates.values()):
        raise HTTPException(422, "费用字段不能清空为null")
    data = {key: getattr(row, key) for key in ("category", "amount", "currency", "reason", "extended_fields")}
    data.update({k: v for k, v in updates.items() if k != "shop"})
    cat = category_for(data["category"])
    validate_input(data, cat, user, db)
    if "shop" in updates:
        row.profile_id = get_profile(db, user, str(updates["shop"])).id
    for key, value in data.items():
        setattr(row, key, value)
    row.category_label, row.category_version = cat["label"], cat.get("version", 1)
    invalidate(row)
    commit(db)
    return row


def identity(user):
    from restock_board.supply_dispatch import identity as current_identity
    return current_identity(user, settings())


def routing_identity(user, selected):
    if selected and "portal_approver_id" in selected:
        return topup_policy.mapped_uid(user), selected["department_id"]
    return identity(user)


def unavailable_approver_reason(category):
    if uses_directory_topup(category):
        return "未找到可用的充值审批人演示人员018，请管理员核对员工目录。"
    return "当前部门暂无可用审批人，可保存草稿。请管理员检查门户充值审批设置和部门组长。"


def topup_departments(user, access=None):
    from . import shop_form_fields as widgets
    uid = topup_policy.mapped_uid(user)
    access = access or fs.transport.token()
    return uid, widgets.departments(access, widgets.person(access, uid))


def directory_topup_routing(user, extended, access, selected):
    from . import shop_form_fields as widgets
    uid, departments = topup_departments(user, access)
    department_id = extended.get(TOPUP_DEPARTMENT_FIELD)
    if not department_id and len(departments) == 1:
        department_id = next(iter(departments))
    if department_id not in departments:
        raise HTTPException(422, "请选择本人有效的飞书发起部门")
    if selected["user_id"] == uid:
        raise HTTPException(409, "审批人不能是申请人本人")
    widgets.person(access, selected["user_id"])
    department = departments[department_id]
    return uid, department_id, department["open_id"], department["name"]


def build_preview(db, user, row, version):
    ensure_editable(row, version)
    cat = category_for(row.category, submit=True)
    profile = get_profile(db, user, row.profile_id)
    selected, policy_hash = select_approver(cat, user, row.extended_fields, db)
    validate_input({k: getattr(row, k) for k in ("amount", "currency", "extended_fields")}, cat, user, db)
    files = files_for(db, row)
    if cat.get("required_attachments") and not files:
        raise HTTPException(422, "请上传该费用类别要求的附件")
    if uses_directory_topup(cat):
        access = fs.transport.token()
        uid, department, open_department, department_name = directory_topup_routing(
            user, row.extended_fields, access, selected)
    else:
        uid, department = routing_identity(user, selected)
        if selected and selected["user_id"] == uid:
            raise HTTPException(409, "审批人名单指向申请人本人，请核对审批人配置")
        access = fs.transport.token()
        open_department = verified_open_department(access, user, uid, department, cat, selected)
        department_name = (selected or {}).get("department_name") or settings().get(
            "operator_department_names", {}).get(str(user.id), "已核验的飞书发起部门")
    definition_hash = fs.definition(access, cat)
    snapshot = {"shop_id": profile.id, "shop_name": profile.name, "amount": str(row.amount),
                "currency": row.currency, "reason": row.reason, "extended_fields": row.extended_fields,
                "approval_code": cat["approval_code"], "flow_name": cat.get("flow_name", cat["label"]),
                "user_id": uid, "department_id": department, "open_department_id": open_department, "applicant_id": user.id,
                "applicant_name": user.full_name or user.username, "definition_hash": definition_hash,
                "category_hash": fs.digest(cat), "attachments": [file_info(a) for a in files],
                "selected_approver": selected, "approver_policy_hash": policy_hash,
                "department_identity_hash": fs.digest({"user_id": uid, "department_id": department, "open_department_id": open_department})}
    fs.form(cat, snapshot, ["preview-file" for _ in files])
    token = secrets.token_urlsafe(32)
    row.form_snapshot = snapshot
    row.preview_hash = hashlib.sha256(token.encode()).hexdigest()
    row.preview_expires_at = now() + timedelta(minutes=10)
    row.submit_status = "READY"
    row.version += 1
    row.updated_at = now()
    commit(db)
    return {"expense": output(db, user, row), "preview_token": token,
            "expires_at": row.preview_expires_at, "flow_name": snapshot["flow_name"],
            "applicant_name": snapshot["applicant_name"], "approver_name": selected["label"] if selected else None,
            "department_name": department_name}


def verified_open_department(access, user, uid, department, category, selected=None):
    if selected and "portal_approver_id" in selected:
        return fs.verify_department(access, uid, department, selected["open_department_id"])
    if not fs.needs_open_department(category):
        return None
    configured = settings().get("operator_open_departments", {}).get(str(user.id))
    return fs.verify_department(access, uid, department, configured)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def archive_submission(db, row, *, category=None, replace_unsubmitted=False):
    from .approval_archive import save_submission
    snapshot = row.form_snapshot or {}
    archived_form = dict(snapshot)
    if category is not None:
        archived_form["category_definition"] = category
    return save_submission(
        db, object_type="expense", object_id=row.id, flow="EXPENSE", owner_id=row.applicant_id,
        approval_code=snapshot["approval_code"], native_uuid=row.request_uuid,
        instance_code=row.instance_code, feishu_user_id=snapshot.get("user_id"),
        department_id=snapshot.get("department_id"),
        input_payload={"client_request_id": row.client_request_id, "shop": row.profile_id,
                       "category": row.category, "category_label": row.category_label,
                       "category_version": row.category_version, "amount": str(row.amount),
                       "currency": row.currency, "reason": row.reason,
                       "extended_fields": row.extended_fields, "applicant_id": row.applicant_id,
                       "applicant_name": row.applicant_name, "previous_id": row.previous_id,
                       "resubmit_reason": row.resubmit_reason},
        form_snapshot=archived_form, attachments=[file_info(a) for a in files_for(db, row)],
        replace_unsubmitted=replace_unsubmitted,
    )


def execute(db, user, row, body):
    if row.submit_status in UNCONFIRMED | {"SUBMITTED"}:
        return row
    ensure_editable(row, body.version)
    if (not body.confirmed or row.submit_status != "READY" or not row.preview_hash
            or not row.preview_expires_at or utc(row.preview_expires_at) <= now()
            or not hmac.compare_digest(row.preview_hash, hashlib.sha256(body.preview_token.encode()).hexdigest())):
        raise HTTPException(409, "预览已失效，请重新核对并确认提交")
    cat = category_for(row.category, submit=True)
    snapshot = row.form_snapshot
    try:
        selected, policy_hash = select_approver(cat, user, row.extended_fields, db, lock=True)
    except HTTPException:
        raise HTTPException(409, "申请人审批人名单已变化，请重新选择并预览") from None
    if selected != snapshot.get("selected_approver") or policy_hash != snapshot.get("approver_policy_hash"):
        raise HTTPException(409, "审批人配置或所选审批人已变化，请重新预览")
    directory_topup = uses_directory_topup(cat)
    if fs.digest(cat) != snapshot.get("category_hash"):
        raise HTTPException(409, "费用配置已变化，请重新预览")
    if not directory_topup:
        uid, department = routing_identity(user, selected)
        if (uid, department) != (snapshot.get("user_id"), snapshot.get("department_id")):
            raise HTTPException(409, "申请人身份已变化，请重新预览")
    files = files_for(db, row, payload=True)
    if [file_info(a) for a in files] != snapshot.get("attachments") or any(hashlib.sha256(a.data).hexdigest() != a.sha256 for a in files):
        raise HTTPException(409, "费用附件已变化，请重新核对")
    access = fs.transport.token()
    if directory_topup:
        uid, department, open_department, _ = directory_topup_routing(user, row.extended_fields, access, selected)
    else:
        open_department = verified_open_department(access, user, uid, department, cat, selected)
    identity_hash = fs.digest({"user_id": uid, "department_id": department, "open_department_id": open_department})
    if identity_hash != snapshot.get("department_identity_hash"):
        raise HTTPException(409, "发起部门身份或部门控件映射已变化，请重新预览")
    if fs.definition(access, cat) != snapshot.get("definition_hash"):
        raise HTTPException(409, "飞书表单定义已变化，请重新预览")
    
    uploads = [SimpleNamespace(name=a.name, mime=a.mime, data=a.data) for a in files]
    row.submit_status = "SUBMITTING"
    row.attempted_at, row.updated_at = now(), now()
    row.version += 1
    row_id, request_uuid = row.id, row.request_uuid
    archive_submission(db, row, category=cat, replace_unsubmitted=True)
    commit(db)
    try:
        codes = [fs.upload(access, a) for a in uploads]
        controls = fs.form(cat, snapshot, codes)
        from .approval_archive import set_controls
        set_controls(db, "expense", row_id, controls)
        commit(db)
        db.rollback()
    except Exception:
        row = reload_claim(db, row_id)
        if row.submit_status == "SUBMITTING" and not row.instance_code:
            row.submit_status, row.attempted_at = "READY", None
            row.result = {"note": "附件或控件准备失败，未调用创建审批；请重新核对后提交"}
            row.preview_hash = None
            row.updated_at = now()
        commit(db)
        return row
    try:
        result = fs.create(access, snapshot, request_uuid, controls,
                           rejection_codes=cat.get("verified_no_instance_error_codes", []))
        code = result.get("instance_code")
        if not isinstance(code, str) or not code:
            raise ValueError("missing receipt")
        row = reload_claim(db, row_id)
        if row.submit_status != "SUBMITTED":
            apply_receipt(db, row, {"instance_code": code, "approval_code": snapshot["approval_code"],
                                   "user_id": snapshot["user_id"], "status": "PENDING"}, source_read=False)
    except fs.CreateRejected:
        row = reload_claim(db, row_id)
        if row.submit_status != "SUBMITTED":
            row.submit_status = "CREATE_REJECTED"
            row.result = {"note": "飞书明确拒绝且已核实未创建实例；保留本版，可复制修正重提"}
            row.updated_at = now()
        commit(db)
    except Exception:
        row = reload_claim(db, row_id)
        if row.submit_status != "SUBMITTED":
            row.submit_status = "UNKNOWN"
            row.result = {"note": "提交结果待核，只能核实原请求，不能重新发起"}
            row.updated_at = now()
            commit(db)
    return row


def reload_claim(db, row_id):
    
    
    db.rollback()
    return db.query(ExpenseRequest).filter_by(id=row_id).populate_existing().with_for_update().one()


def apply_receipt(db, row, data, *, source_read=True):
    snapshot = row.form_snapshot
    if (not data.get("instance_code") or data.get("approval_code") != snapshot.get("approval_code")
            or data.get("user_id") != snapshot.get("user_id")):
        raise HTTPException(409, "原审批回执尚未核实或身份不匹配，请保留原申请等待核查")
    if row.instance_code and row.instance_code != data["instance_code"]:
        raise HTTPException(409, "审批回执与原记录不一致")
    archive_submission(db, row)
    from .approval_archive import bind_instance
    bind_instance(db, "expense", row.id, data["instance_code"], raw_data=data, source_read=source_read)
    row.instance_code, row.submit_status = data["instance_code"], "SUBMITTED"
    if source_read:
        adopted = sync.merge_status(row, data, status_field="approval_status")
        row.result = {"note": "已核实原审批" if adopted else row.sync_error_message, "raw_status": str(data.get("status", "UNKNOWN"))[:40]}
    else:
        
        row.approval_status, row.sync_status = "PENDING", "UNKNOWN"
        row.result = {"note": "已发起，审批结果等待首次同步"}
    row.updated_at = now()
    commit(db)
    return row


def recover(db, row, *, rate_limit=False):
    
    if row.submit_status not in UNCONFIRMED | {"SUBMITTED"}:
        return row
    if rate_limit:
        sync.require_refresh_due(row)
    row.last_polled_at = now()
    commit(db)
    row_id = row.id
    try:
        access = fs.transport.token()
        data = fs.detail(access, row.instance_code or row.request_uuid)
        return apply_receipt(db, reload_claim(db, row_id), data)
    except Exception as exc:
        row = reload_claim(db, row_id)
        sync.fail(row, "RECEIPT_MISMATCH" if isinstance(exc, HTTPException) and exc.status_code == 409 else "FEISHU_READ_FAILED")
        commit(db)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(503, "原审批读取暂不可用，保留原请求等待核实") from None
