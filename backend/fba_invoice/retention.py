"""只清理已确认回传原审批满 30 天的本地发票，保留业务记录与其他附件。"""
from __future__ import annotations

from datetime import date, timedelta
import hashlib
import logging
import os
import re
import stat
import uuid

from sqlalchemy import inspect, text

from fba_automation.jobs import db_now
from fba_inbound.datadir import data_root
from . import storage

log = logging.getLogger(__name__)
KEEP_DAYS = 30
_SHA = re.compile(r"[0-9a-f]{64}")


def _children(folder):
    if folder.is_symlink() or not folder.is_dir():
        return ()
    return sorted(folder.iterdir())


def _candidates():
    """只识别正式发票的两种目录结构，不递归进入临时目录或符号链接。"""
    root = storage.invoice_root()
    for day in _children(root):
        try:
            if date.fromisoformat(day.name).isoformat() != day.name:
                continue
        except ValueError:
            continue
        for folder in _children(day):
            match = re.fullmatch(r"inv([1-9][0-9]*)", folder.name)
            if not match:
                continue
            invoice_id = int(match[1])
            for item in _children(folder):
                if _SHA.fullmatch(item.name):
                    for path in _children(item):
                        if path.suffix.lower() == ".xlsx":
                            yield root, path, invoice_id, None, item.name
                elif item.suffix.lower() == ".xlsx":  
                    yield root, item, invoice_id, None, None

    root = data_root("fba-automation-artifacts")
    for folder in _children(root):
        try:
            if str(uuid.UUID(folder.name)) != folder.name:
                continue
        except ValueError:
            continue
        for path in _children(folder):
            if path.suffix == ".xlsx" and _SHA.fullmatch(path.stem):
                yield root, path, None, folder.name, path.stem


def _signature(root, path):
    
    relative = path.relative_to(root)
    current = root
    for component in (None, *relative.parts):
        if component is not None:
            current = current / component
        if current.is_symlink():
            return None
    path.resolve().relative_to(root.resolve())
    value = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(value.st_mode):
        return None
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns


def _old(value, cutoff):
    return value is not None and value <= cutoff


def _confirmed(conn, instance, cutoff, tables, lock):
    suffix = " FOR UPDATE" if lock else ""
    args = {"instance": instance}
    rows = conn.execute(text(
        "SELECT file_sha256, comment_id, posted_at FROM fba_invoice_comment "
        "WHERE instance_code=:instance" + suffix), args).mappings()
    times = {row["file_sha256"]: [row["posted_at"]] for row in rows
             if str(row["comment_id"] or "").strip()}
    if "fba_comment_delivery" in tables:
        deliveries = conn.execute(text(
            "SELECT file_sha256, state, comment_id, updated_at FROM fba_comment_delivery "
            "WHERE instance_code=:instance AND kind='invoice'" + suffix), args).mappings()
        for row in deliveries:
            digest = row["file_sha256"]
            if row["state"] != "SENT" or not str(row["comment_id"] or "").strip():
                times.pop(digest, None)
            else:
                times.setdefault(digest, []).append(row["updated_at"])
    return {digest for digest, dates in times.items()
            if dates and all(_old(value, cutoff) for value in dates)}


def _eligible(conn, invoice_id, job_id, tables, *, lock):
    suffix = " FOR UPDATE" if lock else ""
    
    linked = []
    if "fba_automation_job" in tables:
        clause = "id=:job" if job_id else "invoice_id=:invoice"
        linked = list(conn.execute(text(
            "SELECT id, invoice_id, instance_code, status, lock_active, lease_until, updated_at "
            f"FROM fba_automation_job WHERE {clause} ORDER BY id" + suffix
        ), {"job": job_id, "invoice": invoice_id}).mappings())
    if job_id:
        if len(linked) != 1:
            return set()
        invoice_id = linked[0]["invoice_id"]
    invoice = conn.execute(text(
        "SELECT instance_code, status, completed_at, updated_at FROM fba_invoice_run "
        "WHERE id=:id" + suffix), {"id": invoice_id}).mappings().first()
    now = db_now(conn)
    cutoff = now - timedelta(days=KEEP_DAYS)
    if (not invoice or invoice["status"] != "DONE"
            or not _old(invoice["completed_at"], cutoff) or not _old(invoice["updated_at"], cutoff)
            or not invoice["instance_code"] or invoice["instance_code"].startswith("local:")):
        return set()
    if any(job["status"] != "COMPLETED" or job["lock_active"]
           or job["lease_until"] is not None and job["lease_until"] >= now
           or not _old(job["updated_at"], cutoff) or job["instance_code"] != invoice["instance_code"]
           for job in linked):
        return set()
    if "fba_invoice_material_request" in tables:
        pending = conn.execute(text(
            "SELECT id FROM fba_invoice_material_request WHERE invoice_id=:id "
            "AND (status IN ('GENERATED', 'QUEUED', 'DISPATCHED') "
            "OR dispatch_until >= CURRENT_TIMESTAMP) LIMIT 1" + suffix
        ), {"id": invoice_id}).first()
        if pending:
            return set()
    return _confirmed(conn, invoice["instance_code"], cutoff, tables, lock)


def _remove(engine, candidate, tables):
    root, path, invoice_id, job_id, expected_digest = candidate
    before = _signature(root, path)
    if before is None:
        return None
    
    with engine.connect() as conn:
        confirmed = _eligible(conn, invoice_id, job_id, tables, lock=False)
    if not confirmed or expected_digest and expected_digest not in confirmed:
        return None
    
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest not in confirmed or expected_digest and digest != expected_digest:
        return None

    with engine.begin() as conn:
        if digest not in _eligible(conn, invoice_id, job_id, tables, lock=True):
            return None
        if _signature(root, path) != before:
            return None
        path.unlink()
    log.info("event=fba_invoice.retention.file_deleted invoice_id=%s job_id=%s sha256=%s bytes=%s",
             invoice_id, job_id, digest, before[2])
    return before[2]


def cleanup(engine):
    """可重复执行；无成功证据、正在恢复、文件被篡改或磁盘未挂载时保留。"""
    result = {"scanned": 0, "deleted": 0, "bytes": 0}
    if not storage.disk_ready():
        log.warning("event=fba_invoice.retention.skipped reason=data_disk_unavailable")
        return result
    inspector = inspect(engine)
    tables = {name for name in ("fba_invoice_run", "fba_invoice_comment", "fba_comment_delivery",
                               "fba_automation_job", "fba_invoice_material_request") if inspector.has_table(name)}
    if not {"fba_invoice_run", "fba_invoice_comment"} <= tables:
        return result
    for candidate in _candidates():
        result["scanned"] += 1
        try:
            size = _remove(engine, candidate, tables)
        except (OSError, ValueError) as error:
            log.warning("event=fba_invoice.retention.file_skipped error_type=%s", type(error).__name__)
            continue
        if size is not None:
            result["deleted"] += 1
            result["bytes"] += size
    log.info("event=fba_invoice.retention.completed scanned=%s deleted=%s bytes=%s", *result.values())
    return result


def tick():
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip() != "scheduler":
        return
    from listing.db import get_db_engine
    try:
        cleanup(get_db_engine())
    except Exception as error:
        log.error("event=fba_invoice.retention.failed error_type=%s", type(error).__name__)


def register_scheduled_job(scheduler):
    from apscheduler.triggers.cron import CronTrigger
    scheduler.add_job(tick, trigger=CronTrigger(hour=3, minute=40, timezone="Asia/Shanghai"),
                      id="fba_invoice_retention", name="清理回传审批满30天的本地发票",
                      replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600)
