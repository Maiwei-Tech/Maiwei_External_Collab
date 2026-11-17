from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from auth.models import User

from .models import TaskExecution

KNOWN_STATUSES = ("running", "success", "failed", "timeout")
TERMINAL_STATUSES = ("success", "failed", "timeout")
REHEARSAL_EXTERNAL_WRITES = {
    "scripts": False,
    "businessDb": False,
    "amazonAds": False,
    "feishu": False,
    "nas": False,
}


def _missing_task_table(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "task_executions" in msg and (
        "does not exist" in msg
        or "undefinedtable" in msg
        or "no such table" in msg
    )


def _safe_all(query):
    try:
        return query.all()
    except (OperationalError, ProgrammingError) as exc:
        if _missing_task_table(exc):
            query.session.rollback()
            return []
        raise


def _ensure_table(db: Session) -> None:
    TaskExecution.__table__.create(bind=db.get_bind(), checkfirst=True)
    from .migrate import ensure_mwkj2_task_schema

    ensure_mwkj2_task_schema(db.get_bind())


def _clean_task_name(task_name: str) -> str:
    name = str(task_name or "").strip()
    if not name:
        raise ValueError("task_name is required")
    return name[:80]


def serialize_execution(row: TaskExecution) -> Dict[str, Any]:
    return {
        "id": row.id,
        "task_name": row.task_name,
        "source": row.source,
        "start_at": row.start_at,
        "end_at": row.end_at,
        "duration_ms": row.duration_ms,
        "status": row.status,
        "exit_code": row.exit_code,
        "error_msg": row.error_msg,
        "meta": row.meta,
        "dry_run": row.dry_run,
        "triggered_by_user_id": row.triggered_by_user_id,
        "triggered_by_name": row.triggered_by_name,
    }


def record_dry_run(
    db: Session,
    *,
    task_name: str,
    user: User,
    feature: Optional[str] = None,
    source: str = "manual",
    meta: Optional[Dict[str, Any]] = None,
) -> TaskExecution:
    _ensure_table(db)
    now = datetime.now()
    payload: Dict[str, Any] = {}
    if meta:
        payload.update(meta)
    if feature:
        payload["feature"] = feature
    payload.update({
        "dryRun": True,
        "cutoverStage": "phase-1-observe-only",
        "realExecution": False,
    })

    row = TaskExecution(
        task_name=_clean_task_name(task_name),
        source=(source or "manual")[:20],
        start_at=now,
        end_at=now,
        duration_ms=0,
        status="success",
        exit_code=0,
        error_msg=None,
        meta=payload,
        dry_run=True,
        triggered_by_user_id=getattr(user, "id", None),
        triggered_by_name=(getattr(user, "full_name", None) or getattr(user, "username", None) or "")[:100],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def record_execution_start(
    db: Session,
    *,
    task_name: str,
    user: User,
    feature: Optional[str] = None,
    source: str = "manual",
    meta: Optional[Dict[str, Any]] = None,
) -> TaskExecution:
    _ensure_table(db)
    now = datetime.now()
    payload: Dict[str, Any] = {}
    if meta:
        payload.update(meta)
    if feature:
        payload["feature"] = feature
    payload.update({
        "dryRun": False,
        "cutoverStage": "phase-2-wrapper",
        "realExecution": True,
    })

    row = TaskExecution(
        task_name=_clean_task_name(task_name),
        source=(source or "manual")[:20],
        start_at=now,
        end_at=None,
        duration_ms=None,
        status="running",
        exit_code=None,
        error_msg=None,
        meta=payload,
        dry_run=False,
        triggered_by_user_id=getattr(user, "id", None),
        triggered_by_name=(getattr(user, "full_name", None) or getattr(user, "username", None) or "")[:100],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def finish_execution(
    db: Session,
    row: TaskExecution,
    *,
    status: str,
    exit_code: Optional[int] = None,
    error_msg: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> TaskExecution:
    _ensure_table(db)
    end_at = datetime.now()
    payload: Dict[str, Any] = {}
    if row.meta:
        payload.update(row.meta)
    if meta:
        payload.update(meta)
    payload.update({
        "dryRun": False,
        "realExecution": True,
    })
    row.end_at = end_at
    row.duration_ms = int((end_at - row.start_at).total_seconds() * 1000) if row.start_at else None
    row.status = status if status in KNOWN_STATUSES else "failed"
    row.exit_code = exit_code
    row.error_msg = (error_msg or "")[:1000] or None
    row.meta = payload
    row.dry_run = False
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def record_rehearsal_execution(
    db: Session,
    *,
    task_name: str,
    user: User,
    feature: Optional[str] = None,
    source: str = "manual",
    meta: Optional[Dict[str, Any]] = None,
    status: str = "success",
    exit_code: Optional[int] = None,
) -> TaskExecution:
    status_value = (status or "success").strip().lower()
    if status_value not in TERMINAL_STATUSES:
        raise ValueError("status must be success, failed, or timeout")

    payload: Dict[str, Any] = {}
    if meta:
        payload.update(meta)
    payload.update({
        "rehearsalOnly": True,
        "legacyRunnerStarted": False,
        "externalWrites": dict(REHEARSAL_EXTERNAL_WRITES),
    })
    row = record_execution_start(
        db,
        task_name=task_name,
        user=user,
        feature=feature,
        source=source,
        meta=payload,
    )
    resolved_exit_code = exit_code
    if resolved_exit_code is None:
        resolved_exit_code = 0 if status_value == "success" else 1
    return finish_execution(
        db,
        row,
        status=status_value,
        exit_code=resolved_exit_code,
        meta=payload,
    )


def list_executions(
    db: Session,
    *,
    task_name: Optional[str] = None,
    limit: int = 50,
    days: Optional[int] = None,
) -> List[TaskExecution]:
    q = db.query(TaskExecution)
    if task_name:
        q = q.filter(TaskExecution.task_name == _clean_task_name(task_name))
    if days:
        since = datetime.now() - timedelta(days=max(1, min(365, int(days))))
        q = q.filter(TaskExecution.start_at >= since)
    return _safe_all(
        q.order_by(TaskExecution.start_at.desc()).limit(max(1, min(200, int(limit or 50))))
    )


def latest_by_task(db: Session, *, days: int = 30) -> Dict[str, TaskExecution]:
    since = datetime.now() - timedelta(days=max(1, min(365, int(days))))
    rows = _safe_all(
        db.query(TaskExecution)
        .filter(TaskExecution.start_at >= since)
        .order_by(TaskExecution.task_name.asc(), TaskExecution.start_at.desc())
    )
    out: Dict[str, TaskExecution] = {}
    for row in rows:
        out.setdefault(row.task_name, row)
    return out


def today_counts_by_task(db: Session) -> Dict[str, Dict[str, int]]:
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = _safe_all(
        db.query(TaskExecution.task_name, TaskExecution.status, func.count(TaskExecution.id))
        .filter(TaskExecution.start_at >= today_start)
        .group_by(TaskExecution.task_name, TaskExecution.status)
    )
    out: Dict[str, Dict[str, int]] = {}
    for task_name, status, count in rows:
        slot = out.setdefault(task_name, {key: 0 for key in KNOWN_STATUSES})
        if status in slot:
            slot[status] = int(count or 0)
    return out


def today_status_counts(db: Session) -> Dict[str, int]:
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = _safe_all(
        db.query(TaskExecution.status, func.count(TaskExecution.id))
        .filter(TaskExecution.start_at >= today_start)
        .group_by(TaskExecution.status)
    )
    out = {key: 0 for key in KNOWN_STATUSES}
    for status, count in rows:
        if status in out:
            out[status] = int(count or 0)
    return out


def running_now(db: Session) -> List[TaskExecution]:
    since = datetime.now() - timedelta(hours=6)
    return _safe_all(
        db.query(TaskExecution)
        .filter(TaskExecution.status == "running", TaskExecution.start_at >= since)
        .order_by(TaskExecution.start_at.desc())
    )


def recent_failures(db: Session, *, limit: int = 20) -> List[TaskExecution]:
    since = datetime.now() - timedelta(hours=24)
    return _safe_all(
        db.query(TaskExecution)
        .filter(TaskExecution.status == "failed", TaskExecution.start_at >= since)
        .order_by(TaskExecution.start_at.desc())
        .limit(max(1, min(100, int(limit or 20))))
    )
