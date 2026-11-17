"""Private, durable portal submissions and source receipts; callers own commits."""
from copy import deepcopy
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException
from sqlalchemy.orm import defer

from . import approval_sync as sync
from .archive_models import ApprovalArchive, ApprovalReceipt
from .expense_feishu import digest
from .expense_models import Attachment, now


def _receipt_content(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key == "form" and isinstance(item, str):
                try:
                    item = json.loads(item)
                except ValueError:
                    pass
            result[key] = _receipt_content(item)
        return result
    if isinstance(value, list):
        return [_receipt_content(item) for item in value]
    if isinstance(value, str) and value.startswith("https://"):
        parsed = urlsplit(value)
        if re.fullmatch(r"lf[0-9]+-approval-sign\.feishucdn\.com", parsed.netloc):
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    return value


def find(db, object_type, object_id, *, lock=False):
    query = db.query(ApprovalArchive).filter_by(object_type=object_type, object_id=object_id)
    return query.populate_existing().with_for_update().first() if lock else query.first()


def save_submission(db, *, object_type, object_id, flow, owner_id, approval_code,
                    native_uuid, instance_code=None, feishu_user_id=None, department_id=None,
                    input_payload=None, form_snapshot=None, files=(), attachments=(),
                    replace_unsubmitted=False):
    row = find(db, object_type, object_id, lock=True)
    if row is not None:
        if (row.owner_id, row.flow, row.approval_code, row.native_uuid) != (
                owner_id, flow, approval_code, native_uuid):
            raise HTTPException(409, "审批留档与原请求不一致")
        if not replace_unsubmitted or row.instance_code:
            return row
        if db.query(ApprovalReceipt.id).filter_by(archive_id=row.id).first():
            raise HTTPException(409, "原审批已有回执，请保留原提交")
    else:
        row = ApprovalArchive(object_type=object_type, object_id=object_id, flow=flow,
                              owner_id=owner_id, approval_code=approval_code, native_uuid=native_uuid)
        db.add(row)
        db.flush()
    row.input_payload = deepcopy(input_payload)
    row.form_snapshot = deepcopy(form_snapshot)
    row.feishu_user_id, row.department_id = feishu_user_id, department_id
    row.attachments = deepcopy(list(attachments))
    for index, file in enumerate(files):
        saved = Attachment(object_type="approval_archive", object_id=row.id, created_by=owner_id,
                           name=file.name, mime=file.mime, size=len(file.data),
                           sha256=sha256(file.data).hexdigest(), data=file.data)
        db.add(saved)
        db.flush()
        row.attachments = [*row.attachments, {"id": saved.id, "name": saved.name, "mime": saved.mime,
                            "size": saved.size, "sha256": saved.sha256, "index": index}]
    row.attachment_sync_status = "OK" if input_payload is not None else "UNKNOWN"
    row.attachment_error = None
    row.updated_at = now()
    if instance_code:
        bind_instance(db, object_type, object_id, instance_code)
    db.flush()
    return row


def set_controls(db, object_type, object_id, controls):
    row = find(db, object_type, object_id, lock=True)
    if row is None:
        raise HTTPException(409, "审批提交留档不存在")
    row.form_snapshot = {**(row.form_snapshot or {}), "controls": deepcopy(controls)}
    row.updated_at = now()
    db.flush()


def bind_instance(db, object_type, object_id, instance_code, *, raw_data=None, source_read=True):
    row = find(db, object_type, object_id, lock=True)
    if row is None:
        return None
    if row.instance_code and row.instance_code != instance_code:
        raise HTTPException(409, "审批回执与门户留档不一致")
    if raw_data is not None and (raw_data.get("instance_code") != instance_code
            or raw_data.get("approval_code") != row.approval_code
            or (row.feishu_user_id and raw_data.get("user_id") != row.feishu_user_id)):
        raise HTTPException(409, "审批原单与留档流程或申请人不一致")
    row.instance_code = instance_code
    if source_read and raw_data is not None:
        checksum = digest(raw_data)
        previous = db.query(ApprovalReceipt.raw_data).filter_by(archive_id=row.id).order_by(
            ApprovalReceipt.received_at.desc(), ApprovalReceipt.id.desc()).first()
        unchanged = previous is not None and _receipt_content(previous.raw_data) == _receipt_content(raw_data)
        if not unchanged and not db.query(ApprovalReceipt.id).filter_by(archive_id=row.id, raw_sha256=checksum).first():
            status = str(raw_data.get("status", "UNKNOWN")).upper()
            db.add(ApprovalReceipt(archive_id=row.id, raw_sha256=checksum,
                   raw_data=deepcopy(raw_data), status=status if status in sync.TERMINAL | {"PENDING"} else "UNKNOWN"))
        if sync.merge_status(row, raw_data, status_field="status"):
            if _complete_form(raw_data) or not row.raw_data:
                row.raw_data = deepcopy(raw_data)
            if not _complete_form(raw_data):
                row.sync_status, row.sync_error_code = "PARTIAL", "INCOMPLETE_FORM"
                row.sync_error_message = "审批状态已读取，完整表单等待后台重新读取"
            if not row.feishu_user_id:
                row.feishu_user_id = raw_data.get("user_id")
    elif row.status == "UNKNOWN":
        row.status = "PENDING"
    row.updated_at = now()
    db.flush()
    return row


def _complete_form(data):
    form = data.get("form")
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except ValueError:
            return False
    return isinstance(form, list) and bool(form) and all(isinstance(item, dict) for item in form)


def _local_controls(fields, controls):
    definitions = {field["id"]: field for field in fields}
    result = deepcopy(controls)
    for control in result:
        field = definitions.get(control.get("id"), {})
        control.setdefault("name", field.get("name", "表单字段"))
        if control.get("type") == "fieldList":
            control["value"] = [_local_controls(field.get("children", []), row) for row in control["value"]]
        elif control.get("type") in {"radioV2", "checkboxV2"}:
            labels = {item["value"]: item["text"] for item in field.get("options", [])}
            value = control.get("value")
            control["value"] = [labels.get(v, v) for v in value] if isinstance(value, list) else labels.get(value, value)
        elif control.get("type") == "amount":
            control["ext"] = {"currency": control.get("currency", field.get("currency"))}
    return result


def source_data(row):
    """A saved source read wins; initial submitted controls remain available offline."""
    data = deepcopy(row.raw_data or {})
    if not _complete_form(data):
        snapshot = row.form_snapshot or {}
        data["form"] = _local_controls(snapshot.get("fields", []), snapshot.get("controls", []))
    data.update(instance_code=row.instance_code, approval_code=row.approval_code, user_id=row.feishu_user_id)
    data["status"] = row.status
    if row.source_started_at:
        data["start_time"] = str(int(sync.utc(row.source_started_at).timestamp() * 1000))
    if row.source_finished_at:
        data["end_time"] = str(int(sync.utc(row.source_finished_at).timestamp() * 1000))
    return data


def require_full_access(db, user, row):
    """Full files remain private to the submitter and every referenced shop stays scoped."""
    if row.owner_id != user.id or not user.is_active:
        raise HTTPException(404, "审批留档不存在或不可访问")
    if row.object_type == "expense":
        from .expenses import expense_for
        from .acl import get_profile
        expense = expense_for(db, user, row.object_id)
        if row.raw_data and _complete_form(row.raw_data):
            from .approval_detail import _topup_fields
            _topup_fields(row.raw_data, get_profile(db, user, expense.profile_id), expense)
        return
    values = (row.input_payload or {}).get("values")
    if values is not None:
        if row.flow == "PAYMENT":
            from .payment_form import resolve_rows
            resolve_rows(db, user, values)
        elif row.flow == "SHOP_DISABLE":
            from .shop_form_router import scoped_shops
            scoped_shops(db, user, values)
        if not row.raw_data or not _complete_form(row.raw_data):
            return
    if row.flow != "SHOP_APPLICATION":
        
        from .approval_detail import _visible_names
        from . import payment_link, stop_link
        data = source_data(row)
        names = _visible_names(db, user)
        if row.flow == "PAYMENT":
            source_rows = payment_link._form_rows(data)
            submission = payment_link.own_submission(db, user, row.instance_code)
            visible = payment_link.visible_rows(data, names) + payment_link.own_public_rows(data, submission)
            if not source_rows or len(visible) != len(source_rows):
                raise HTTPException(404, "审批留档不存在或不可访问")
        elif any(not names.get(stop_link._site_text(item).casefold()) for item in stop_link._form(data)):
            raise HTTPException(404, "审批留档不存在或不可访问")


def attachment_metadata(db, row):
    ids = [item["id"] for item in row.attachments or [] if item.get("id")]
    saved = {item.id: item for item in db.query(Attachment).options(defer(Attachment.data)).filter(
        Attachment.id.in_(ids)).all()} if ids else {}
    result, seen = [], set()
    for item in row.attachments or []:
        fid = item.get("id")
        if fid not in saved or fid in seen:
            continue
        seen.add(fid)
        file = saved[fid]
        result.append({"id": file.id, "name": file.name, "mime": file.mime,
                       "size": file.size, "sha256": file.sha256})
    return result
