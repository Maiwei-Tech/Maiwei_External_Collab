"""Explicit, transactional import of a complete private Feishu snapshot.

No HTTP, configuration, DDL or startup jobs: callers provide a verified archive
and own the transaction. Raw financial forms never belong in public responses.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Iterable
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from approval.payment_statistics_models import PaymentImportRun, PaymentInstance, PaymentLine
from approval.payment_statistics_parser import parse_payment_instance


APPROVAL_CODE = "00000000-0000-4000-8000-d6904a3f8a16"


def raw_digest(data: dict) -> str:
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _aware(value: datetime | str) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def prepare_archive(manifest: dict, records: Iterable[dict], group_labels) -> list[dict]:
    """Validate every record before opening a database write transaction."""
    if (manifest.get("approval_code") != APPROVAL_CODE
            or manifest.get("requested_from_ms") != 1
            or manifest.get("listing_complete") is not True
            or manifest.get("error_count") != 0):
        raise ValueError("archive_scope_or_completeness_invalid")
    pages = manifest.get("pages", [])
    if (not pages or pages[-1].get("has_more") is not False
            or any(page.get("has_more") is not True for page in pages[:-1])):
        raise ValueError("archive_pagination_incomplete")
    cutoff = int(manifest["cutoff_ms"])
    prepared, seen = [], set()
    for record in records:
        data = record["raw_data"]
        code = data.get("instance_code")
        if (not code or code in seen or record.get("code") != code
                or data.get("approval_code") != APPROVAL_CODE
                or data.get("approval_name") != "付款申请"):
            raise ValueError("archive_identity_invalid")
        if raw_digest(data) != record["sha256"]:
            raise ValueError("archive_hash_invalid")
        started = int(data["start_time"])
        if not 1 <= started <= cutoff or not data.get("status") or not data.get("serial_number"):
            raise ValueError("archive_metadata_invalid")
        seen.add(code)
        parsed = parse_payment_instance(data, group_labels)
        prepared.append({
            "instance_code": code, "approval_code": APPROVAL_CODE,
            "approval_name": data["approval_name"], "serial_number": data["serial_number"],
            "status": data["status"], "reverted": data.get("reverted"),
            "source_start_ms": started,
            "source_end_ms": int(data["end_time"]) if data.get("end_time") else None,
            "raw_data": data, "raw_sha256": record["sha256"],
            "fetched_at": _aware(record["fetched_at"]), **parsed,
        })
    if len(prepared) != manifest.get("listed_count") or len(prepared) != manifest.get("fetched_count"):
        raise ValueError("archive_count_mismatch")
    if sum(page["count"] for page in pages) != len(prepared):
        raise ValueError("archive_page_count_mismatch")
    return prepared


def import_archive(session: Session, manifest: dict, prepared: list[dict]) -> PaymentImportRun:
    """Replace derived rows atomically; an older fetch cannot overwrite a newer one.

    Caller must wrap this in session.begin(). No commit is performed here.
    A failure rolls back the run and every instance, preserving the prior import.
    """
    run = PaymentImportRun(
        id=str(uuid4()), approval_code=APPROVAL_CODE, requested_from_ms=1,
        cutoff_ms=manifest["cutoff_ms"], status="IMPORTING",
        listed_count=manifest["listed_count"], fetched_count=len(prepared),
        eligible_row_count=0, excluded_row_count=0, error_count=0, manifest=dict(manifest),
    )
    session.add(run)
    session.flush()
    skipped = 0
    for item in prepared:
        code = item["instance_code"]
        current = session.scalar(select(PaymentInstance).where(
            PaymentInstance.instance_code == code).with_for_update())
        if current and _aware(current.fetched_at) > item["fetched_at"]:
            skipped += 1
            continue
        values = {key: value for key, value in item.items() if key != "lines"}
        values["import_run_id"] = run.id
        if current is None:
            session.add(PaymentInstance(**values))
        else:
            for key, value in values.items():
                setattr(current, key, value)
        session.flush()
        session.execute(delete(PaymentLine).where(PaymentLine.instance_code == code))
        for line in item["lines"]:
            session.add(PaymentLine(instance_code=code, **line))
            if line["included"]:
                run.eligible_row_count += 1
            else:
                run.excluded_row_count += 1
    run.manifest = {**manifest, "skipped_newer_count": skipped}
    run.status = "COMPLETE" if not skipped else "COMPLETE_WITH_NEWER"
    run.finished_at = datetime.now(timezone.utc)
    session.flush()
    return run
