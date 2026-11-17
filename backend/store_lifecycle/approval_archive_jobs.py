"""Bounded approval backfill and reads; every network call runs outside a transaction."""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from time import monotonic
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import exists, inspect, or_
from sqlalchemy.orm import defer

from auth.models import User
from . import approval_archive, approval_sync, expense_feishu as fs, payment_form
from .approval_hub import FORMS
from .approval_reference import NATIVE_CODE
from .archive_models import ApprovalArchive
from .expense_models import Attachment, ExpenseRequest, now
from .expenses import file_info, files_for
from .form_models import FormSubmission
from .topup_policy import mapped_uid


def _source(db, object_type, object_id, *, lock=False):
    model = FormSubmission if object_type == "form_submission" else ExpenseRequest
    query = db.query(model).filter_by(id=object_id)
    if lock:
        query = query.populate_existing().with_for_update(skip_locked=True)
    return query.first()


def _seed(session_factory, limit):
    """Create missing private archives without guessing legacy input or doing HTTP."""
    per_source = max(1, min(limit, 100) // 2)
    with session_factory() as db, db.begin():
        missing = ~exists().where(ApprovalArchive.object_type == "form_submission",
                                  ApprovalArchive.object_id == FormSubmission.id)
        rows = db.query(FormSubmission).filter(
            missing, FormSubmission.rejected.is_(False),
            FormSubmission.flow.in_(("SHOP_APPLICATION", "SHOP_DISABLE", "PAYMENT")),
        ).order_by(FormSubmission.created_at, FormSubmission.id).with_for_update(skip_locked=True).limit(per_source)
        for source in rows:
            context = source.context or {}
            approval_archive.save_submission(db, object_type="form_submission", object_id=source.id,
                flow=source.flow, owner_id=source.owner_id, native_uuid=source.native_uuid,
                approval_code=context.get("approval_code") or FORMS[source.flow][1],
                instance_code=source.instance_code, feishu_user_id=context.get("user_id"))
        missing = ~exists().where(ApprovalArchive.object_type == "expense",
                                  ApprovalArchive.object_id == ExpenseRequest.id)
        rows = db.query(ExpenseRequest).filter(missing, ExpenseRequest.deleted.is_(False), or_(
            ExpenseRequest.instance_code.is_not(None),
            ExpenseRequest.submit_status.in_(("SUBMITTING", "UNKNOWN", "SUBMITTED")),
        )).order_by(ExpenseRequest.created_at, ExpenseRequest.id).with_for_update(skip_locked=True).limit(per_source)
        for source in rows:
            snapshot = source.form_snapshot or {}
            archive = approval_archive.save_submission(db, object_type="expense", object_id=source.id,
                flow="EXPENSE", owner_id=source.applicant_id, native_uuid=source.request_uuid,
                approval_code=snapshot.get("approval_code") or FORMS["EXPENSE"][1],
                instance_code=source.instance_code, feishu_user_id=snapshot.get("user_id"),
                department_id=snapshot.get("department_id"), form_snapshot=snapshot,
                input_payload={"client_request_id": source.client_request_id, "shop": source.profile_id,
                    "category": source.category, "amount": str(source.amount), "currency": source.currency,
                    "reason": source.reason, "extended_fields": source.extended_fields,
                    "applicant_id": source.applicant_id, "applicant_name": source.applicant_name},
                attachments=[file_info(file) for file in files_for(db, source)])
            if source.approval_status in approval_sync.TERMINAL | {"PENDING"}:
                archive.status = source.approval_status
                for field in ("source_started_at", "source_finished_at", "source_updated_at", "terminal_at"):
                    setattr(archive, field, getattr(source, field))
            archive.attachment_sync_status = "UNKNOWN"


def _source_matches(archive, source):
    if archive.object_type == "form_submission":
        return (source.flow in {"SHOP_APPLICATION", "SHOP_DISABLE", "PAYMENT"}
                and not source.rejected and archive.owner_id == source.owner_id
                and archive.native_uuid == source.native_uuid and archive.flow == source.flow
                and archive.approval_code == ((source.context or {}).get("approval_code") or FORMS[source.flow][1]))
    snapshot = source.form_snapshot or {}
    return (not source.deleted and (source.instance_code or source.submit_status in {"SUBMITTING", "UNKNOWN", "SUBMITTED"})
            and archive.owner_id == source.applicant_id
            and archive.native_uuid == source.request_uuid and archive.flow == "EXPENSE"
            and archive.approval_code == (snapshot.get("approval_code") or FORMS["EXPENSE"][1]))


def _claim(session_factory, archive_id):
    with session_factory() as db, db.begin():
        initial = db.query(ApprovalArchive.object_type, ApprovalArchive.object_id).filter_by(id=archive_id).first()
        if initial is None or initial.object_type not in {"form_submission", "expense"}:
            return None
        
        source = _source(db, initial.object_type, initial.object_id, lock=True)
        if source is None:
            return None
        row = db.query(ApprovalArchive).options(defer(ApprovalArchive.raw_data),
            defer(ApprovalArchive.input_payload), defer(ApprovalArchive.form_snapshot)).filter_by(
                id=archive_id).populate_existing().with_for_update(skip_locked=True).first()
        if row is None or not _source_matches(row, source):
            return None
        if row.last_polled_at and approval_sync.utc(row.last_polled_at) > now() - timedelta(seconds=60):
            return None
        if source.instance_code:
            if row.instance_code and row.instance_code != source.instance_code:
                approval_sync.fail(row, "RECEIPT_MISMATCH", "原提交与审批留档不一致，保留已有资料")
                return None
            row.instance_code = source.instance_code
        actor = db.get(User, row.owner_id)
        claim = now()
        row.last_polled_at = claim
        return SimpleNamespace(id=row.id, object_type=row.object_type, object_id=row.object_id,
            approval_code=row.approval_code, native_uuid=row.native_uuid, instance_code=row.instance_code,
            feishu_user_id=row.feishu_user_id, username=actor.username if actor and actor.is_active else None,
            attachments=deepcopy(row.attachments or []), claimed_at=claim)


def _read(claim):
    uid = claim.feishu_user_id or (mapped_uid(SimpleNamespace(username=claim.username)) if claim.username else None)
    if not uid:
        raise HTTPException(409, "无法核实原申请人的飞书身份")
    data = fs.detail(fs.transport.token(), claim.instance_code or claim.native_uuid)
    code = data.get("instance_code") if isinstance(data, dict) else None
    if (not isinstance(code, str) or not NATIVE_CODE.fullmatch(code) or code.isdigit()
            or data.get("approval_code") != claim.approval_code or data.get("user_id") != uid
            or (claim.instance_code and code != claim.instance_code)):
        raise HTTPException(409, "原审批与留档流程或申请人不一致")
    return data


def _store_files(db, row, downloaded):
    metadata = deepcopy(row.attachments or [])
    ids = [item["id"] for item in metadata if item.get("id")]
    existing_files = db.query(Attachment).options(defer(Attachment.data)).filter(Attachment.id.in_(ids)).all() if ids else []
    by_content = {(file.name, file.sha256): file for file in existing_files}
    for file in downloaded:
        checksum = sha256(file["data"]).hexdigest()
        saved = by_content.get((file["name"], checksum))
        if saved is None:
            saved = Attachment(object_type="approval_archive", object_id=row.id, created_by=row.owner_id,
                name=file["name"], mime=file["mime"], size=len(file["data"]), sha256=checksum, data=file["data"])
            db.add(saved)
            db.flush()
            by_content[saved.name, saved.sha256] = saved
        if any(item.get("source_key") == file["source_key"] and item.get("id") == saved.id for item in metadata):
            continue
        match = next((item for item in metadata if item.get("id") == saved.id and not item.get("source_key")), None)
        if match is not None:
            match["source_key"] = file["source_key"]
        else:
            metadata.append({**file_info(saved), "source_key": file["source_key"]})
    row.attachments = metadata


def _adopt(session_factory, claim, data, downloaded, attachment_error):
    with session_factory() as db, db.begin():
        source = _source(db, claim.object_type, claim.object_id, lock=True)
        if source is None:
            return False
        row = db.query(ApprovalArchive).filter_by(id=claim.id).populate_existing().with_for_update().first()
        if row is None or approval_sync.utc(row.last_polled_at) != approval_sync.utc(claim.claimed_at):
            return False
        if not _source_matches(row, source) or (source.instance_code and source.instance_code != data["instance_code"]):
            raise HTTPException(409, "原提交已变化，保留已有审批资料")
        source.instance_code = data["instance_code"]
        if claim.object_type == "form_submission" and source.flow == "PAYMENT":
            payment_form.link_receipt(db, source, data)
        elif claim.object_type == "expense":
            source.submit_status = "SUBMITTED"
            approved = approval_sync.merge_status(source, data, status_field="approval_status")
            source.result = {"note": "已核实原审批" if approved else source.sync_error_message,
                             "raw_status": str(data.get("status", "UNKNOWN"))[:40]}
            source.updated_at = now()
        approval_archive.bind_instance(db, claim.object_type, claim.object_id, data["instance_code"], raw_data=data)
        if row.sync_status == "OK":
            _store_files(db, row, downloaded)
            row.attachment_sync_status = "PARTIAL" if attachment_error else "OK"
            row.attachment_error = attachment_error
        return True


def _failed(session_factory, claim, exc):
    with session_factory() as db, db.begin():
        row = db.query(ApprovalArchive).filter_by(id=claim.id).populate_existing().with_for_update().first()
        if row is None or approval_sync.utc(row.last_polled_at) != approval_sync.utc(claim.claimed_at):
            return
        approval_sync.fail(row, "RECEIPT_MISMATCH" if isinstance(exc, HTTPException) and exc.status_code == 409
                           else "FEISHU_READ_FAILED", "审批资料读取失败，保留已保存的内容和附件")


def poll_approval_archives(session_factory, *, limit=20, budget_seconds=45):
    """The existing approval-poll gate owns invocation; this function never creates approvals."""
    from .approval_archive_files import collect_files

    counts = {"read": 0, "failed": 0, "skipped": 0}
    limit = max(0, min(limit, 100))
    if not limit or budget_seconds <= 0:
        return counts
    started = monotonic()
    with session_factory() as db:
        if not {"store_lifecycle_approval_archives", "store_lifecycle_approval_receipts"} <= set(inspect(db.connection()).get_table_names()):
            return counts
    _seed(session_factory, limit)
    with session_factory() as db:
        tick = now()
        native = exists().where(
            FormSubmission.id == ApprovalArchive.object_id,
            ApprovalArchive.object_type == "form_submission",
            FormSubmission.owner_id == ApprovalArchive.owner_id,
            FormSubmission.native_uuid == ApprovalArchive.native_uuid,
            FormSubmission.flow == ApprovalArchive.flow,
            FormSubmission.flow.in_(("SHOP_APPLICATION", "SHOP_DISABLE", "PAYMENT")),
            FormSubmission.rejected.is_(False),
        )
        expense = exists().where(
            ExpenseRequest.id == ApprovalArchive.object_id,
            ApprovalArchive.object_type == "expense",
            ApprovalArchive.flow == "EXPENSE",
            ExpenseRequest.applicant_id == ApprovalArchive.owner_id,
            ExpenseRequest.request_uuid == ApprovalArchive.native_uuid,
            ExpenseRequest.deleted.is_(False),
            or_(ExpenseRequest.instance_code.is_not(None),
                ExpenseRequest.submit_status.in_(("SUBMITTING", "UNKNOWN", "SUBMITTED"))),
        )
        ids = [item.id for item in db.query(ApprovalArchive.id).filter(
            or_(native, expense),
            or_(ApprovalArchive.last_polled_at.is_(None), ApprovalArchive.last_polled_at <= tick - timedelta(seconds=60)),
            or_(ApprovalArchive.status.notin_(approval_sync.TERMINAL), ApprovalArchive.terminal_at.is_(None),
                ApprovalArchive.terminal_at >= tick - timedelta(days=7), ApprovalArchive.raw_data.is_(None),
                ApprovalArchive.attachment_sync_status != "OK", ApprovalArchive.sync_status != "OK"),
        ).order_by(ApprovalArchive.last_polled_at.asc().nullsfirst(), ApprovalArchive.created_at, ApprovalArchive.id)
            .limit(limit).all()]
    for archive_id in ids:
        if monotonic() - started >= budget_seconds:
            break
        claim = _claim(session_factory, archive_id)
        if claim is None:
            counts["skipped"] += 1
            continue
        try:
            data = _read(claim)
            downloaded, error = collect_files(data, claim.attachments)
            if _adopt(session_factory, claim, data, downloaded, error):
                counts["read"] += 1
            else:
                counts["skipped"] += 1
        except Exception as exc:
            _failed(session_factory, claim, exc)
            counts["failed"] += 1
    return counts
