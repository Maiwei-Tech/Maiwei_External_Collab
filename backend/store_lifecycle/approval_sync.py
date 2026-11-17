"""Read-only approval reconciliation. Source time never becomes local polling time."""
from datetime import datetime, timedelta, timezone
from time import monotonic
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import or_

from .expense_models import ApprovalLink, now
from . import expense_feishu as fs
from . import payment_link

TERMINAL = {"APPROVED", "REJECTED", "CANCELED", "DELETED"}
MIN_REFRESH_SECONDS = 60
STALE_SECONDS = 15 * 60


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def source_time(value):
    
    
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    try:
        numeric = int(value)
        if str(numeric) != str(value) or numeric <= 0:
            return None
        return datetime.fromtimestamp(numeric / 1000, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def approval_url(instance_code):
    if not instance_code:
        return None
    return ("https://applink.feishu.cn/client/mini_program/open?mode=appCenter"
            "&appId=external_demo_identity&path=" + quote(
                "pc/pages/in-process/index?instanceId=" + instance_code, safe=""))


def metadata(row):
    quality = row.sync_status or "UNKNOWN"
    if quality == "OK" and row.synced_at and now() - utc(row.synced_at) > timedelta(seconds=STALE_SECONDS):
        quality = "STALE"
    refresh_after = utc(row.last_polled_at) + timedelta(seconds=MIN_REFRESH_SECONDS) if row.last_polled_at else None
    return {"source": "feishu.approval.v4.instance", "source_quality": quality,
            "source_started_at": row.source_started_at, "source_finished_at": row.source_finished_at,
            "source_updated_at": row.source_updated_at, "synced_at": row.synced_at,
            "last_polled_at": row.last_polled_at, "terminal_at": row.terminal_at,
            "sync_error_code": row.sync_error_code, "sync_error_message": row.sync_error_message,
            "refresh_after": refresh_after, "approval_url": approval_url(row.instance_code)}


def require_refresh_due(row):
    if row.last_polled_at and now() - utc(row.last_polled_at) < timedelta(seconds=MIN_REFRESH_SECONDS):
        raise HTTPException(429, "原审批刚刚核实过，请稍后再刷新")


def fail(row, code="FEISHU_READ_FAILED", message="审批来源读取失败，保留上次已核实状态"):
    row.sync_status, row.sync_error_code, row.sync_error_message = "ERROR", code, message
    row.last_polled_at = now()


def merge_status(row, data, *, status_field):
    """Return whether a receipt was adopted, preserving terminal/source ordering."""
    received = now()
    row.last_polled_at = received
    raw = str(data.get("status", "UNKNOWN")).upper()
    status = raw if raw in TERMINAL | {"PENDING"} else "UNKNOWN"
    previous = getattr(row, status_field)
    started, finished = source_time(data.get("start_time")), source_time(data.get("end_time"))
    
    
    source_updated = finished if status in TERMINAL else None
    conflict = (previous in TERMINAL and status != previous) or (
        source_updated and row.source_updated_at and source_updated < utc(row.source_updated_at))
    if conflict:
        row.sync_status, row.sync_error_code = "STALE", "LATE_OR_CONFLICTING_RECEIPT"
        row.sync_error_message = "收到迟到或冲突回执，保留已核实终态与源时间"
        return False
    if status == "UNKNOWN":
        fail(row, "UNRECOGNIZED_STATUS", "审批返回未适配状态，保留上次状态等待核验")
        return False
    if started and finished and finished < started:
        fail(row, "INVALID_SOURCE_TIME", "审批源起止时间冲突，保留上次状态等待核验")
        return False
    setattr(row, status_field, status)
    if started:
        row.source_started_at = started
    if finished:
        row.source_finished_at = finished
    if source_updated:
        row.source_updated_at = source_updated
    if status in TERMINAL and row.terminal_at is None:
        row.terminal_at = received  
    row.sync_status, row.sync_error_code, row.sync_error_message = "OK", None, None
    row.synced_at = received
    return True


def link_output(row, *, can_refresh=False):
    selected = None
    if row.flow_type == 'SHOP_DISABLE' and row.stop_row_number is not None:
        selected = {'row_number': row.stop_row_number, 'site_text': row.stop_site_text,
                    'platform': row.stop_platform, 'source_fingerprint': row.stop_source_fingerprint}
    return {"id": row.id, "instance_code": row.instance_code, "flow_type": row.flow_type,
            "status": row.status, "allocation_note": row.allocation_note,
            "selected_row": selected,
            **({"payment_rows": payment_link.output(row)} if row.flow_type == "PAYMENT" else {}),
            "created_at": row.created_at, "capabilities": {"can_refresh": can_refresh}, **metadata(row)}


def merge_link(row, data):
    if (not isinstance(data, dict) or data.get("instance_code") != row.instance_code
            or data.get("approval_code") != row.approval_code):
        raise HTTPException(409, "审批回执与已关联实例或流程不匹配，保留原记录")
    if row.flow_type == 'PAYMENT':
        if not payment_link.still_matches(row, data):
            row.last_polled_at, row.sync_status, row.sync_error_code = now(), 'STALE', 'PAYMENT_ROWS_CHANGED'
            row.sync_error_message = '付款申请的店铺归属或明细发生变化，保留原记录供财务核对'
            return False
    if row.flow_type == 'SHOP_DISABLE' and row.stop_row_number is not None:
        from .stop_link import still_matches
        if not still_matches(row, data):
            row.last_polled_at, row.sync_status, row.sync_error_code = now(), 'STALE', 'STOP_ROW_CHANGED'
            row.sync_error_message = '原单平台或停用明细归属信息已变化，保留原关联供管理者核对'
            return False
    return merge_status(row, data, status_field="status")


def refresh_link(db, row, *, access=None, rate_limit=True):
    if rate_limit:
        require_refresh_due(row)
    row_id, instance_code = row.id, row.instance_code
    row.last_polled_at = now()
    db.commit()  
    try:
        data = fs.detail(access or fs.transport.token(), instance_code)
        db.rollback()
        row = db.query(ApprovalLink).filter_by(id=row_id).populate_existing().with_for_update().one()
        merge_link(row, data)
        db.commit()
    except Exception as exc:
        db.rollback()
        row = db.query(ApprovalLink).filter_by(id=row_id).populate_existing().with_for_update().one()
        fail(row, "RECEIPT_MISMATCH" if isinstance(exc, HTTPException) and exc.status_code == 409 else "FEISHU_READ_FAILED")
        db.commit()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(503, "审批来源暂不可用，已保留原关联状态") from None
    return row


def poll_linked_approvals(session_factory, *, limit=20, budget_seconds=45):
    """Caller owns scheduler gate; terminal records are revisited for seven days."""
    cutoff = now() - timedelta(days=7)
    with session_factory() as db:
        ids = [x.id for x in db.query(ApprovalLink.id).filter(
            or_(ApprovalLink.status.notin_(TERMINAL), ApprovalLink.terminal_at.is_(None), ApprovalLink.terminal_at >= cutoff),
            or_(ApprovalLink.last_polled_at.is_(None), ApprovalLink.last_polled_at <= now() - timedelta(seconds=MIN_REFRESH_SECONDS)),
        ).order_by(ApprovalLink.last_polled_at.asc().nullsfirst(), ApprovalLink.created_at, ApprovalLink.id).limit(min(limit, 100)).all()]
    counts = {"read": 0, "failed": 0, "skipped": 0}
    start = monotonic()
    for row_id in ids:
        if monotonic() - start >= budget_seconds:
            break
        with session_factory() as db:
            row = db.query(ApprovalLink).filter_by(id=row_id).with_for_update(skip_locked=True).first()
            if row is None:
                counts["skipped"] += 1
                continue
            try:
                refresh_link(db, row)
                counts["read"] += 1
            except HTTPException as exc:
                counts["skipped" if exc.status_code == 429 else "failed"] += 1
    return counts
