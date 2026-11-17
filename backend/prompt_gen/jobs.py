from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from sqlalchemy import case, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import database as _db
from ai_generation_queue import (
    DEFAULT_LEASE_SECONDS,
    FINAL_STATUSES,
    GLOBAL_ADVISORY_LOCK_KEY,
    LANE_SHARED,
    LANE_VNEXT,
    PRIORITY_MANUAL,
    QUEUE_PROMPT_GEN,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    claim_execution_slot,
    queue_position,
    has_queued_jobs,
)
from prompt_gen.engine import (  # noqa: F401 - 对外仍从 prompt_gen.jobs 取
    VNEXT_SNAPSHOT_MARKER,
    drawdev_engine_clause,
    drawdev_job_engine,
)
from prompt_gen.job_assets import (
    cleanup_asset_paths,
    collect_job_asset_paths,
    save_input_snapshot,
)
from prompt_gen.job_progress import (
    canonicalize_drawdev_event,
    latest_drawdev_progress,
    public_drawdev_events,
    upsert_drawdev_event,
)
from prompt_gen.models import PromptGenJob
from prompt_gen import storage
from prompt_gen.service import (
    persist_drawdev_progress_image,
    persist_drawdev_full_job_result,
    stream_draw_dev_images,
    stream_draw_dev_prompts,
)
from prompt_gen.vnext_bridge import (
    GENERATION_TERMINAL_STATUSES,
    PLANNING_TERMINAL_STATUSES,
    VNextBridgeError,
    VNextClient,
    current_versions,
    latest_user_question,
    unresolved_assets,
    vnext_bridge_enabled,
    vnext_failure_message,
    vnext_progress,
    workstation_metadata,
    workstation_prompts,
)


JOB_DRAWDEV_PROMPTS = "drawdev_prompts"
JOB_DRAWDEV_IMAGES = "drawdev_images"
JOB_DRAWDEV_FULL = "drawdev_full"


def _positive_timeout_from_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default




DRAWDEV_EXECUTION_TIMEOUT_SECONDS = min(
    _positive_timeout_from_env("PROMPT_GEN_EXECUTION_TIMEOUT_SECONDS", 10 * 60),
    DEFAULT_LEASE_SECONDS - 60,
)
VNEXT_PLANNING_TIMEOUT_SECONDS = _positive_timeout_from_env(
    "PROMPT_GEN_VNEXT_PLANNING_TIMEOUT_SECONDS",
    900,
)
VNEXT_GENERATION_TIMEOUT_SECONDS = _positive_timeout_from_env(
    "PROMPT_GEN_VNEXT_GENERATION_TIMEOUT_SECONDS",
    1800,
)


VNEXT_EXECUTION_TIMEOUT_SECONDS = _positive_timeout_from_env(
    "PROMPT_GEN_VNEXT_EXECUTION_TIMEOUT_SECONDS",
    VNEXT_PLANNING_TIMEOUT_SECONDS + VNEXT_GENERATION_TIMEOUT_SECONDS + 300,
)


VNEXT_LEASE_SECONDS = 10 * 60
VNEXT_LEASE_RENEW_SECONDS = 60
VNEXT_LEASE_RETRY_SECONDS = 10
VNEXT_RESULT_CHECK_HINT = "请先核对 Draw 端已有结果，避免重复生成。"
VNEXT_INTERRUPTED_MESSAGE = (
    "门户任务已中断，Draw 端可能仍在运行或已有图片。" + VNEXT_RESULT_CHECK_HINT
)


def _drawdev_full_execution_timeout_seconds(engine: str = "legacy") -> int:
    return (
        VNEXT_EXECUTION_TIMEOUT_SECONDS
        if engine == "vnext"
        else DRAWDEV_EXECUTION_TIMEOUT_SECONDS
    )

ADVISORY_LOCK_KEY = GLOBAL_ADVISORY_LOCK_KEY
logger = logging.getLogger("prompt_gen.drawdev_queue")

_worker_guard = threading.Lock()

_worker_task: Optional[asyncio.Task] = None
_vnext_worker_task: Optional[asyncio.Task] = None
_supervisor_task: Optional[asyncio.Task] = None





WORKER_DISABLED_ENV = "PROMPT_GEN_WORKER_DISABLED"
_disabled_notice_shown = False


def prompt_gen_worker_disabled() -> bool:
    return os.environ.get(WORKER_DISABLED_ENV, "").strip().lower() in {"1", "true", "yes", "on"}







CLOCK_SKEW_TOLERANCE_SECONDS = 60


def clock_skew_seconds(db: Session) -> Optional[float]:
    """本机时钟与库时钟的偏差秒数;非 PG 或探测失败返回 None(放行,不阻拦启动)。

    只在 PG 上有意义:sqlite 的 CURRENT_TIMESTAMP 是 UTC,拿来比会全员误报。
    """
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return None
    try:
        db_now = db.execute(text("SELECT now()")).scalar()
    except Exception:
        logger.warning("event=worker.clock_probe.failed")
        return None
    if db_now is None:
        return None
    if db_now.tzinfo is not None:
        
        db_now = db_now.replace(tzinfo=None)
    return abs((datetime.now() - db_now).total_seconds())


def _worker_clock_is_sane(db_factory: Optional[Callable[[], Session]]) -> bool:
    factory = db_factory or _db.SessionLocal
    if factory is None:
        return True
    db = factory()
    try:
        skew = clock_skew_seconds(db)
    finally:
        db.close()
    if skew is None or skew <= CLOCK_SKEW_TOLERANCE_SECONDS:
        return True
    logger.error(
        "event=worker.clock_skew.refused host=%s skew_s=%.1f tolerance_s=%s",
        socket.gethostname(),
        skew,
        CLOCK_SKEW_TOLERANCE_SECONDS,
    )
    print(
        f"[prompt_gen] 本机时钟与数据库相差 {skew:.0f}s(容忍 {CLOCK_SKEW_TOLERANCE_SECONDS}s),"
        "拒绝启动 prompt_gen worker —— 时钟不一致会把生产队列任务的 deadline 写歪,"
        "导致真实用户的任务被判「超时」秒杀。请先校正本机时区(应为 UTC+8);"
        "开发机请用 backend/start-dev.ps1 启动。"
    )
    return False


def make_lease_owner(prefix: str = "prompt-gen") -> str:
    host = socket.gethostname() or "host"
    return f"{prefix}:{host}:{uuid.uuid4().hex[:12]}"


def _json_loads(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value or "")
    except Exception:
        return fallback


def enqueue_prompt_job(
    db: Session,
    *,
    job_type: str,
    payload: Dict[str, Any],
    requested_by_id: int,
    requested_by_name: str,
    priority: int = PRIORITY_MANUAL,
) -> PromptGenJob:
    row = PromptGenJob(
        job_type=job_type,
        priority=priority,
        status=STATUS_QUEUED,
        requested_by_id=requested_by_id,
        requested_by_name=requested_by_name or "",
        payload_json=json.dumps(payload, ensure_ascii=False),
        events_json="[]",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def enqueue_drawdev_full_job(
    db: Session,
    *,
    payload: Dict[str, Any],
    request_key: str,
    requested_by_id: int,
    requested_by_name: str,
    priority: int = PRIORITY_MANUAL,
) -> Tuple[PromptGenJob, bool]:
    """Create one durable DrawDev workflow, or return the idempotent match."""
    clean_key = (request_key or "").strip()
    existing = (
        db.query(PromptGenJob)
        .filter(
            PromptGenJob.requested_by_id == int(requested_by_id),
            PromptGenJob.request_key == clean_key,
        )
        .first()
    )
    if existing is not None:
        logger.info(
            "event=job.enqueue.idempotent_hit job_id=%s user_id=%s",
            existing.id,
            requested_by_id,
        )
        return existing, False

    snapshot_started = time.perf_counter()
    snapshot, persisted_bytes = save_input_snapshot(payload)
    snapshot["workflow"] = "vnext" if payload.get("engine") == "vnext" else "legacy"
    snapshot_ms = int((time.perf_counter() - snapshot_started) * 1000)
    row = PromptGenJob(
        job_type=JOB_DRAWDEV_FULL,
        priority=priority,
        status=STATUS_QUEUED,
        requested_by_id=requested_by_id,
        requested_by_name=requested_by_name or "",
        request_key=clean_key,
        display_name=str(payload.get("product_name") or "")[:200],
        phase="queued",
        payload_json=json.dumps(payload, ensure_ascii=False),
        input_snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        events_json="[]",
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        cleanup = cleanup_asset_paths(collect_job_asset_paths(snapshot, []))
        logger.warning(
            "event=input_snapshot.compensated user_id=%s deleted=%s missing=%s failed=%s",
            requested_by_id,
            cleanup["deleted"],
            cleanup["missing"],
            len(cleanup["failed"]),
        )
        existing = (
            db.query(PromptGenJob)
            .filter(
                PromptGenJob.requested_by_id == int(requested_by_id),
                PromptGenJob.request_key == clean_key,
            )
            .first()
        )
        if existing is None:
            raise
        logger.info(
            "event=job.enqueue.idempotent_hit job_id=%s user_id=%s",
            existing.id,
            requested_by_id,
        )
        return existing, False
    except Exception as commit_error:
        try:
            db.rollback()
            existing = (
                db.query(PromptGenJob)
                .filter(
                    PromptGenJob.requested_by_id == int(requested_by_id),
                    PromptGenJob.request_key == clean_key,
                )
                .first()
            )
        except Exception:
            logger.warning(
                "event=input_snapshot.cleanup_deferred user_id=%s image_count=%s reason=commit_state_unknown",
                requested_by_id,
                len(snapshot["images"]),
            )
            raise commit_error.with_traceback(commit_error.__traceback__) from None

        if existing is not None:
            existing_snapshot = _json_loads(existing.input_snapshot_json, None)
            if not isinstance(existing_snapshot, dict):
                logger.warning(
                    "event=input_snapshot.cleanup_deferred job_id=%s user_id=%s image_count=%s reason=snapshot_unreadable",
                    existing.id,
                    requested_by_id,
                    len(snapshot["images"]),
                )
                raise commit_error.with_traceback(commit_error.__traceback__) from None
            if existing_snapshot == snapshot:
                logger.warning(
                    "event=job.enqueue.commit_recovered job_id=%s user_id=%s image_count=%s",
                    existing.id,
                    requested_by_id,
                    len(snapshot["images"]),
                )
                return existing, False

            cleanup = cleanup_asset_paths(collect_job_asset_paths(snapshot, []))
            logger.warning(
                "event=input_snapshot.compensated user_id=%s deleted=%s missing=%s failed=%s",
                requested_by_id,
                cleanup["deleted"],
                cleanup["missing"],
                len(cleanup["failed"]),
            )
            logger.info(
                "event=job.enqueue.idempotent_hit job_id=%s user_id=%s",
                existing.id,
                requested_by_id,
            )
            return existing, False

        cleanup = cleanup_asset_paths(collect_job_asset_paths(snapshot, []))
        logger.warning(
            "event=input_snapshot.compensated user_id=%s deleted=%s missing=%s failed=%s",
            requested_by_id,
            cleanup["deleted"],
            cleanup["missing"],
            len(cleanup["failed"]),
        )
        raise
    db.refresh(row)
    logger.info(
        "event=job.enqueue.created job_id=%s user_id=%s image_count=%s input_bytes=%s snapshot_ms=%s position=%s",
        row.id,
        requested_by_id,
        len(snapshot["images"]),
        persisted_bytes,
        snapshot_ms,
        prompt_job_position(db, int(row.id)),
    )
    return row, True


def claim_next_prompt_job(
    db: Session,
    *,
    lease_owner: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: Optional[datetime] = None,
    lane: str = LANE_SHARED,
) -> Optional[PromptGenJob]:
    row = claim_execution_slot(
        db,
        queue_type=QUEUE_PROMPT_GEN,
        lease_owner=lease_owner,
        lease_seconds=lease_seconds,
        now=now,
        lane=lane,
    )
    return row if isinstance(row, PromptGenJob) else None


def cancel_prompt_job(
    db: Session,
    job_id: int,
    *,
    now: Optional[datetime] = None,
) -> PromptGenJob:
    """Cancel a queued job or a running job whose execution lease is stale."""
    now = now or datetime.now()
    query = db.query(PromptGenJob).filter(PromptGenJob.id == int(job_id))
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    row = query.first()
    if row is None:
        raise LookupError("Prompt Gen 任务不存在")
    cancellable = row.status == STATUS_QUEUED or (
        row.status == STATUS_RUNNING
        and (row.lease_expires_at is None or row.lease_expires_at <= now)
    )
    if not cancellable:
        raise ValueError("只能取消排队中的任务,或租约已过期的孤儿任务;执行中的请等它结束或租约过期")
    return finish_prompt_job(
        db,
        int(row.id),
        status=STATUS_CANCELLED,
        error_message="管理员手工取消",
        now=now,
    )


def _locked_prompt_job(db: Session, job_id: int) -> Optional[PromptGenJob]:
    query = db.query(PromptGenJob).filter(PromptGenJob.id == int(job_id))
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    return query.populate_existing().first()


def cancel_user_drawdev_job(
    db: Session,
    job_id: int,
    *,
    requested_by_id: int,
    now: Optional[datetime] = None,
) -> PromptGenJob:
    """Cancel an owner's queued durable DrawDev task without touching live work."""
    now = now or datetime.now()
    row = _locked_prompt_job(db, job_id)
    if row is None or row.job_type != JOB_DRAWDEV_FULL:
        raise LookupError("套图任务不存在")
    if int(row.requested_by_id) != int(requested_by_id):
        raise PermissionError("只能操作自己的套图任务")

    old_status = row.status
    if old_status == STATUS_CANCELLED:
        logger.info(
            "event=job.cancel.user job_id=%s user_id=%s old_status=cancelled result=idempotent",
            row.id,
            requested_by_id,
        )
        return row
    if old_status != STATUS_QUEUED:
        raise ValueError("执行中的任务不能取消，请等待任务结束")

    row.status = STATUS_CANCELLED
    row.phase = "cancelled"
    row.finished_at = now
    row.payload_json = "{}"
    row.lease_owner = ""
    row.lease_expires_at = None
    row.error_message = "用户已取消任务"
    row.notification_read_at = now
    db.commit()
    db.refresh(row)
    logger.info(
        "event=job.cancel.user job_id=%s user_id=%s old_status=%s result=cancelled",
        row.id,
        requested_by_id,
        old_status,
    )
    return row


def _clear_drawdev_asset_references(
    db: Session,
    row: PromptGenJob,
    cleanup: Dict[str, Any],
) -> Tuple[PromptGenJob, Dict[str, Any], bool]:
    if cleanup.get("failed"):
        return row, cleanup, False

    row.input_snapshot_json = "{}"
    row.events_json = "[]"
    try:
        db.commit()
    except Exception as commit_error:
        db.rollback()
        try:
            persisted = (
                db.query(PromptGenJob)
                .filter(PromptGenJob.id == int(row.id))
                .populate_existing()
                .first()
            )
        except Exception:
            logger.warning(
                "event=job.assets.reference_clear job_id=%s result=unknown",
                row.id,
            )
            raise commit_error.with_traceback(commit_error.__traceback__) from None
        if persisted is None:
            raise commit_error.with_traceback(commit_error.__traceback__) from None
        row = persisted
        if row.input_snapshot_json != "{}" or row.events_json != "[]":
            cleanup = dict(cleanup)
            cleanup["failed"] = ["reference-clear-pending"]
            logger.warning(
                "event=job.assets.reference_clear job_id=%s result=pending",
                row.id,
            )
            return row, cleanup, False
        logger.warning(
            "event=job.assets.reference_clear job_id=%s result=commit_recovered",
            row.id,
        )
        return row, cleanup, True

    db.refresh(row)
    return row, cleanup, True


def dismiss_user_drawdev_job(
    db: Session,
    job_id: int,
    *,
    requested_by_id: int,
    now: Optional[datetime] = None,
) -> Tuple[PromptGenJob, Dict[str, Any]]:
    """Hide an owner's terminal task, then clean only non-history failure assets."""
    now = now or datetime.now()
    row = _locked_prompt_job(db, job_id)
    if row is None or row.job_type != JOB_DRAWDEV_FULL:
        raise LookupError("套图任务不存在")
    if int(row.requested_by_id) != int(requested_by_id):
        raise PermissionError("只能操作自己的套图任务")
    if row.status not in FINAL_STATUSES:
        raise ValueError("任务尚未结束")

    visibility_changed = False
    if row.dismissed_at is None:
        row.dismissed_at = now
        visibility_changed = True
    if row.notification_read_at is None:
        row.notification_read_at = now
        visibility_changed = True
    if visibility_changed:
        db.commit()
        db.refresh(row)

    cleanup: Dict[str, Any] = {"deleted": 0, "missing": 0, "failed": []}
    if row.status == STATUS_SUCCEEDED or row.result_history_id is not None:
        logger.info(
            "event=job.dismiss.user job_id=%s user_id=%s status=%s cleanup_pending=0",
            row.id,
            requested_by_id,
            row.status,
        )
        return row, cleanup

    snapshot = _json_loads(row.input_snapshot_json, {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    events = _json_loads(row.events_json, [])
    if not isinstance(events, list):
        events = []
    cleanup = cleanup_asset_paths(collect_job_asset_paths(snapshot, events))
    row, cleanup, _cleared = _clear_drawdev_asset_references(db, row, cleanup)
    logger.info(
        "event=job.dismiss.user job_id=%s user_id=%s status=%s cleanup_pending=%s",
        row.id,
        requested_by_id,
        row.status,
        bool(cleanup.get("failed")),
    )
    logger.info(
        "event=job.assets.cleanup job_id=%s deleted=%s missing=%s failed=%s",
        row.id,
        int(cleanup.get("deleted") or 0),
        int(cleanup.get("missing") or 0),
        len(cleanup.get("failed") or []),
    )
    return row, cleanup


def cleanup_dismissed_drawdev_assets(
    db: Session,
    *,
    limit: int = 20,
) -> int:
    """Retry bounded cleanup for dismissed failed/cancelled DrawDev tasks."""
    safe_limit = max(0, min(int(limit), 20))
    if safe_limit == 0:
        return 0
    query = (
        db.query(PromptGenJob)
        .filter(
            PromptGenJob.job_type == JOB_DRAWDEV_FULL,
            PromptGenJob.status.in_((STATUS_FAILED, STATUS_CANCELLED)),
            PromptGenJob.dismissed_at.is_not(None),
            PromptGenJob.result_history_id.is_(None),
            or_(
                PromptGenJob.input_snapshot_json != "{}",
                PromptGenJob.events_json != "[]",
            ),
        )
        .order_by(PromptGenJob.dismissed_at, PromptGenJob.id)
        .limit(safe_limit)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update(skip_locked=True)
    rows = query.populate_existing().all()
    clear_ids: List[int] = []
    for row in rows:
        snapshot = _json_loads(row.input_snapshot_json, {})
        if not isinstance(snapshot, dict):
            snapshot = {}
        events = _json_loads(row.events_json, [])
        if not isinstance(events, list):
            events = []
        cleanup = cleanup_asset_paths(collect_job_asset_paths(snapshot, events))
        if not cleanup.get("failed"):
            row.input_snapshot_json = "{}"
            row.events_json = "[]"
            clear_ids.append(int(row.id))
        logger.info(
            "event=job.assets.cleanup job_id=%s deleted=%s missing=%s failed=%s retry=1",
            row.id,
            int(cleanup.get("deleted") or 0),
            int(cleanup.get("missing") or 0),
            len(cleanup.get("failed") or []),
        )
    if not clear_ids:
        db.rollback()
        return 0
    try:
        db.commit()
    except Exception:
        db.rollback()
        try:
            confirmed = (
                db.query(PromptGenJob)
                .filter(
                    PromptGenJob.id.in_(clear_ids),
                    PromptGenJob.input_snapshot_json == "{}",
                    PromptGenJob.events_json == "[]",
                )
                .count()
            )
        except Exception:
            db.rollback()
            logger.warning(
                "event=job.assets.reference_clear_batch attempted=%s result=unknown",
                len(clear_ids),
            )
            return 0
        logger.warning(
            "event=job.assets.reference_clear_batch attempted=%s confirmed=%s",
            len(clear_ids),
            confirmed,
        )
        return int(confirmed)
    return len(clear_ids)


def prompt_job_position(db: Session, job_id: int) -> int:
    return queue_position(db, QUEUE_PROMPT_GEN, job_id)


def drawdev_job_to_summary(
    db: Session,
    row: PromptGenJob,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now or datetime.now()
    position = prompt_job_position(db, int(row.id)) if row.status == STATUS_QUEUED else 0
    queued_for = 0
    if row.created_at is not None and row.status == STATUS_QUEUED:
        queued_for = max(0, int((now - row.created_at).total_seconds()))
    execution_elapsed = 0
    if row.started_at is not None:
        end = row.finished_at or now
        execution_elapsed = max(0, int((end - row.started_at).total_seconds()))
    events = _json_loads(row.events_json, [])
    progress = latest_drawdev_progress(events if isinstance(events, list) else [])
    return {
        "id": int(row.id),
        "job_type": row.job_type,
        "display_name": row.display_name or "",
        "engine": drawdev_job_engine(row),
        "status": row.status,
        "phase": row.phase or "",
        "outcome": row.outcome or "",
        "position": position,
        "ahead_count": max(0, position - 1),
        "queued_for_seconds": queued_for,
        "execution_elapsed_seconds": execution_elapsed,
        "images_ok": int(row.images_ok or 0),
        "images_total": int(row.images_total or 0),
        "result_history_id": int(row.result_history_id) if row.result_history_id else None,
        "error_message": row.error_message or "",
        "progress": progress,
        "created_at": row.created_at,
        "started_at": row.started_at,
        "deadline_at": row.deadline_at,
        "finished_at": row.finished_at,
        "notification_read_at": row.notification_read_at,
    }


def list_user_drawdev_jobs(
    db: Session,
    requested_by_id: int,
    *,
    view: str = "recent",
    limit: int = 20,
    offset: int = 0,
    engine: Optional[str] = None,
) -> Tuple[List[PromptGenJob], int, int]:
    if view not in {"recent", "all"}:
        raise ValueError("view must be recent or all")
    base = db.query(PromptGenJob).filter(
        PromptGenJob.requested_by_id == int(requested_by_id),
        PromptGenJob.job_type == JOB_DRAWDEV_FULL,
        PromptGenJob.dismissed_at.is_(None),
    )
    if engine is not None:
        
        base = base.filter(drawdev_engine_clause(PromptGenJob.input_snapshot_json, engine))
    total = base.count()
    active_statuses = (STATUS_QUEUED, STATUS_RUNNING)
    active_count = base.filter(PromptGenJob.status.in_(active_statuses)).count()
    if view == "recent":
        active = (
            base.filter(PromptGenJob.status.in_(active_statuses))
            .order_by(PromptGenJob.created_at.desc(), PromptGenJob.id.desc())
            .all()
        )
        terminal = (
            base.filter(PromptGenJob.status.in_(FINAL_STATUSES))
            .order_by(PromptGenJob.created_at.desc(), PromptGenJob.id.desc())
            .limit(3)
            .all()
        )
        return active + terminal, total, active_count
    active_first = case((PromptGenJob.status.in_(active_statuses), 0), else_=1)
    rows = (
        base.order_by(active_first, PromptGenJob.created_at.desc(), PromptGenJob.id.desc())
        .offset(max(0, int(offset)))
        .limit(max(1, min(int(limit), 100)))
        .all()
    )
    return rows, total, active_count


def mark_drawdev_job_notification_read(
    db: Session,
    job_id: int,
    *,
    requested_by_id: int,
    now: Optional[datetime] = None,
) -> PromptGenJob:
    row = db.query(PromptGenJob).filter(PromptGenJob.id == int(job_id)).first()
    if row is None or row.job_type != JOB_DRAWDEV_FULL:
        raise LookupError("套图任务不存在")
    if int(row.requested_by_id) != int(requested_by_id):
        raise PermissionError("只能操作自己的套图任务")
    if row.status not in FINAL_STATUSES:
        raise ValueError("任务尚未结束")
    if row.notification_read_at is None:
        row.notification_read_at = now or datetime.now()
        db.commit()
        db.refresh(row)
        logger.info(
            "event=notification.read job_id=%s user_id=%s",
            row.id,
            requested_by_id,
        )
    return row


def _locked_running_drawdev_job(
    db: Session,
    job_id: int,
    lease_owner: str,
) -> Optional[PromptGenJob]:
    query = db.query(PromptGenJob).filter(
        PromptGenJob.id == int(job_id),
        PromptGenJob.job_type == JOB_DRAWDEV_FULL,
        PromptGenJob.status == STATUS_RUNNING,
        PromptGenJob.lease_owner == lease_owner,
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    return query.first()


def prepare_drawdev_full_execution(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    now: Optional[datetime] = None,
) -> bool:
    """Start the execution clock only after the queue claim has succeeded."""
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if row is None:
        db.rollback()
        return False
    started_at = row.started_at or now
    row.started_at = started_at
    timeout_seconds = _drawdev_full_execution_timeout_seconds(drawdev_job_engine(row))
    row.deadline_at = started_at + timedelta(seconds=timeout_seconds)
    row.phase = "prompts"
    row.outcome = ""
    row.notification_read_at = None
    db.commit()
    queue_ms = max(0, int((started_at - row.created_at).total_seconds() * 1000)) if row.created_at else 0
    logger.info(
        "event=job.execution.started job_id=%s user_id=%s queue_ms=%s timeout_s=%s attempts=%s "
        "worker_pid=%s lease_owner=%r",
        row.id,
        row.requested_by_id,
        queue_ms,
        timeout_seconds,
        int(row.attempts or 0),
        os.getpid(),
        lease_owner,
    )
    return True


def bind_drawdev_vnext_project(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    project_id: str,
    now: Optional[datetime] = None,
) -> bool:
    """Keep the upstream association before any source upload or paid run."""
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if (
        row is None
        or drawdev_job_engine(row) != "vnext"
        or (row.deadline_at is not None and row.deadline_at <= now)
        or row.lease_expires_at is None
        or row.lease_expires_at <= now
    ):
        db.rollback()
        return False
    snapshot = _json_loads(row.input_snapshot_json, {})
    snapshot["vnext_project_id"] = project_id
    row.input_snapshot_json = json.dumps(snapshot, ensure_ascii=False)
    db.commit()
    logger.info(
        "event=job.vnext.project_bound job_id=%s worker_pid=%s lease_owner=%r project_id=%r",
        job_id, os.getpid(), lease_owner, project_id,
    )
    return True


def set_drawdev_full_phase(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    phase: str,
    now: Optional[datetime] = None,
) -> bool:
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if row is None or (row.deadline_at is not None and row.deadline_at <= now):
        db.rollback()
        return False
    previous_phase = row.phase or ""
    previous_updated_at = row.updated_at
    row.phase = phase[:32]
    db.commit()
    phase_ms = (
        max(0, int((now - previous_updated_at).total_seconds() * 1000))
        if previous_updated_at
        else 0
    )
    logger.info(
        "event=job.phase.changed job_id=%s from_phase=%s phase=%s phase_ms=%s",
        job_id,
        previous_phase,
        phase[:32],
        phase_ms,
    )
    return True


def record_drawdev_full_event(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    event: Dict[str, Any],
    now: Optional[datetime] = None,
) -> bool:
    now = now or datetime.now()
    canonical_event = canonicalize_drawdev_event(event)
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if row is None or (row.deadline_at is not None and row.deadline_at <= now):
        db.rollback()
        return False
    events = _json_loads(row.events_json, [])
    updated_events = upsert_drawdev_event(
        events if isinstance(events, list) else [],
        event,
    )
    row.events_json = json.dumps(updated_events, ensure_ascii=False)
    try:
        db.commit()
    except Exception as commit_error:
        try:
            db.rollback()
            recovered = (
                db.query(PromptGenJob)
                .filter(
                    PromptGenJob.id == int(job_id),
                    PromptGenJob.job_type == JOB_DRAWDEV_FULL,
                )
                .first()
            )
            if recovered is None:
                return False
            recovered_events = json.loads(recovered.events_json or "[]")
            if not isinstance(recovered_events, list):
                raise ValueError("invalid drawdev progress snapshot")
            if canonical_event is None or not any(
                canonicalize_drawdev_event(item) == canonical_event
                for item in recovered_events
                if isinstance(item, dict)
            ):
                return False
            row = recovered
            updated_events = recovered_events
        except Exception:
            image_count = int(bool(
                canonical_event
                and canonical_event.get("type") == "image"
                and canonical_event.get("ok")
                and canonical_event.get("path")
            ))
            logger.warning(
                "event=job.progress_image.cleanup_deferred job_id=%s image_count=%s "
                "reason=commit_state_unknown",
                job_id,
                image_count,
            )
            raise commit_error.with_traceback(commit_error.__traceback__) from None
        logger.warning(
            "event=job.progress.commit_recovered job_id=%s event_type=%s event_count=%s",
            job_id,
            canonical_event.get("type") if canonical_event else "unknown",
            len(updated_events),
        )
    logger.info(
        "event=job.progress.recorded job_id=%s phase=%s event_type=%s seq=%s "
        "event_count=%s images_ok=%s",
        row.id,
        row.phase,
        canonical_event.get("type") if canonical_event else "unknown",
        max((int(item.get("seq") or 0) for item in updated_events), default=0),
        len(updated_events),
        sum(
            1
            for item in updated_events
            if item.get("type") == "image" and item.get("ok")
        ),
    )
    return True


def fail_drawdev_full_job(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    error_message: str,
    now: Optional[datetime] = None,
    allow_expired_deadline: bool = False,
) -> bool:
    """Fail only the still-owned running row; stale workers cannot overwrite it."""
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if row is None or (
        not allow_expired_deadline
        and row.deadline_at is not None
        and row.deadline_at <= now
    ):
        db.rollback()
        return False
    failed_phase = row.phase or "unknown"
    row.status = STATUS_FAILED
    row.phase = "failed"
    row.outcome = ""
    row.finished_at = now
    row.lease_owner = ""
    row.lease_expires_at = None
    row.error_message = (error_message or "生成失败，请重新发起。")[:2000]
    row.payload_json = "{}"
    row.notification_read_at = None
    db.commit()
    execution_ms = max(0, int((now - row.started_at).total_seconds() * 1000)) if row.started_at else 0
    logger.warning(
        "event=job.execution.failed job_id=%s user_id=%s phase=%s execution_ms=%s",
        row.id,
        row.requested_by_id,
        failed_phase,
        execution_ms,
    )
    return True


def drawdev_full_job_is_owned(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    now: Optional[datetime] = None,
) -> bool:
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    return bool(row is not None and (row.deadline_at is None or row.deadline_at > now))


def renew_drawdev_full_lease(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    lease_seconds: int,
    now: Optional[datetime] = None,
) -> bool:
    """Extend the lease of a still-owned running job; False once it is no longer ours.

    An already expired lease counts as lost even if the reaper has not run yet:
    from that moment the lane looks free and another process may have claimed
    the next job, so renewing would let two jobs run on a one-job lane.
    """
    now = now or datetime.now()
    row = _locked_running_drawdev_job(db, job_id, lease_owner)
    if (
        row is None
        or (row.deadline_at is not None and row.deadline_at <= now)
        or row.lease_expires_at is None
        or row.lease_expires_at <= now
    ):
        db.rollback()
        return False
    expires_at = now + timedelta(seconds=lease_seconds)
    row.lease_expires_at = expires_at
    db.commit()
    logger.info(
        "event=job.vnext.lease_renewed job_id=%s worker_pid=%s lease_owner=%r lease_expires_at=%s",
        job_id, os.getpid(), lease_owner, expires_at.isoformat(),
    )
    return True


def append_prompt_job_event(db: Session, job_id: int, event: Dict[str, Any]) -> None:
    row = db.query(PromptGenJob).filter(PromptGenJob.id == job_id).first()
    if row is None:
        raise LookupError("prompt gen job not found")
    events = _json_loads(row.events_json, [])
    if not isinstance(events, list):
        events = []
    events.append(event)
    row.events_json = json.dumps(events, ensure_ascii=False)
    db.commit()


def finish_prompt_job(
    db: Session,
    job_id: int,
    *,
    status: str,
    error_message: str = "",
    now: Optional[datetime] = None,
) -> PromptGenJob:
    if status not in FINAL_STATUSES:
        raise ValueError("prompt gen job final status must be succeeded, failed, or cancelled")
    row = db.query(PromptGenJob).filter(PromptGenJob.id == job_id).first()
    if row is None:
        raise LookupError("prompt gen job not found")
    row.status = status
    row.finished_at = now or datetime.now()
    row.lease_owner = ""
    row.lease_expires_at = None
    row.error_message = (error_message or "")[:2000]
    if row.job_type == JOB_DRAWDEV_FULL:
        row.payload_json = "{}"
    db.commit()
    db.refresh(row)
    return row


def prompt_job_to_payload(row: PromptGenJob, *, position: int = 0) -> Dict[str, Any]:
    events = _json_loads(row.events_json, [])
    if not isinstance(events, list):
        events = []
    if row.job_type == JOB_DRAWDEV_FULL:
        events = public_drawdev_events(int(row.id), events)
    return {
        "id": int(row.id),
        "job_type": row.job_type,
        "status": row.status,
        "display_name": row.display_name or "",
        "engine": drawdev_job_engine(row) if row.job_type == JOB_DRAWDEV_FULL else "legacy",
        "phase": row.phase or "",
        "outcome": row.outcome or "",
        "position": position,
        "ahead_count": max(0, position - 1),
        "events": events,
        "error_message": row.error_message or "",
        "progress": (
            latest_drawdev_progress(events)
            if row.job_type == JOB_DRAWDEV_FULL
            else None
        ),
        "images_ok": int(row.images_ok or 0),
        "images_total": int(row.images_total or 0),
        "result_history_id": int(row.result_history_id) if row.result_history_id else None,
        "attempts": int(row.attempts or 0),
        "created_at": row.created_at,
        "started_at": row.started_at,
        "deadline_at": row.deadline_at,
        "finished_at": row.finished_at,
        "notification_read_at": row.notification_read_at,
    }


def drawdev_job_to_detail(row: PromptGenJob, *, position: int = 0) -> Dict[str, Any]:
    detail = prompt_job_to_payload(row, position=position)
    for field in (
        "created_at",
        "started_at",
        "deadline_at",
        "finished_at",
        "notification_read_at",
    ):
        value = detail.get(field)
        if isinstance(value, datetime):
            detail[field] = value.isoformat()
    events = _json_loads(row.events_json, [])
    detail["events"] = public_drawdev_events(
        int(row.id),
        events if isinstance(events, list) else [],
    )

    snapshot = _json_loads(row.input_snapshot_json, {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    public_images: List[Dict[str, Any]] = []
    raw_images = snapshot.get("images")
    if isinstance(raw_images, list):
        for index, image in enumerate(raw_images):
            if not isinstance(image, dict):
                continue
            slot = str(
                image.get("slot")
                or ("primary" if index == 0 else f"reference_{index}")
            )[:64]
            try:
                size = max(0, int(image.get("size") or 0))
            except (TypeError, ValueError, OverflowError):
                size = 0
            public_images.append({
                "slot": slot,
                "filename": str(image.get("filename") or "")[:200],
                "size": size,
                "hint": str(image.get("hint") or "")[:500],
                "url": (
                    f"/api/prompt-gen/jobs/{int(row.id)}/input-image/{quote(slot, safe='')}"
                    if image.get("path")
                    else ""
                ),
            })
    competitor_url = str(snapshot.get("competitor_url") or "")[:2000] or None
    detail["input_snapshot"] = {
        "product_name": str(snapshot.get("product_name") or "")[:200],
        "dimensions": str(snapshot.get("dimensions") or "")[:500],
        "competitor_url": competitor_url,
        "workflow": str(snapshot.get("workflow") or "")[:64],
        "vnext_project_id": str(snapshot.get("vnext_project_id") or "")[:160],
        "images": public_images,
    }
    return detail


def _payload_images(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    images = payload.get("images")
    if isinstance(images, list) and images:
        return [img for img in images if isinstance(img, dict)]
    image = payload.get("image")
    return [image] if isinstance(image, dict) else []


def _open_db(db_factory: Optional[Callable[[], Session]]) -> Session:
    factory = db_factory or _db.SessionLocal
    return factory()


def _load_job_runtime(
    db_factory: Callable[[], Session],
    job_id: int,
) -> Tuple[str, Dict[str, Any], Dict[str, Any], int, str]:
    db = db_factory()
    try:
        row = db.query(PromptGenJob).filter(PromptGenJob.id == job_id).first()
        if row is None:
            raise LookupError("prompt gen job not found")
        payload = _json_loads(row.payload_json, {})
        if not isinstance(payload, dict):
            payload = {}
        input_snapshot = _json_loads(row.input_snapshot_json, {})
        if not isinstance(input_snapshot, dict):
            input_snapshot = {}
        return (
            row.job_type,
            payload,
            input_snapshot,
            int(row.requested_by_id),
            row.requested_by_name or "",
        )
    finally:
        db.close()


async def _append_event(db_factory: Callable[[], Session], job_id: int, event: Dict[str, Any]) -> None:
    db = db_factory()
    try:
        append_prompt_job_event(db, job_id, event)
    finally:
        db.close()


async def _record_drawdev_event(
    db_factory: Callable[[], Session],
    job_id: int,
    lease_owner: str,
    event: Dict[str, Any],
) -> bool:
    db = db_factory()
    try:
        return record_drawdev_full_event(
            db,
            job_id,
            lease_owner=lease_owner,
            event=event,
        )
    finally:
        db.close()


def _cleanup_progress_assets(
    paths: List[str],
    *,
    job_id: int,
    reason: str,
) -> None:
    try:
        cleanup = cleanup_asset_paths(paths)
        deleted = int(cleanup.get("deleted") or 0)
        missing = int(cleanup.get("missing") or 0)
        failed = len(cleanup.get("failed") or [])
    except Exception:
        deleted = 0
        missing = 0
        failed = len(paths)
    logger.info(
        "event=job.progress_image.cleanup job_id=%s reason=%s deleted=%s missing=%s failed=%s",
        job_id,
        reason,
        deleted,
        missing,
        failed,
    )


def _decode_ndjson_events(chunk: Any) -> List[Dict[str, Any]]:
    text_value = chunk.decode("utf-8", "replace") if isinstance(chunk, bytes) else str(chunk)
    events: List[Dict[str, Any]] = []
    for line in text_value.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _fail_owned_drawdev_job(
    db_factory: Callable[[], Session],
    job_id: int,
    lease_owner: str,
    message: str,
    *,
    allow_expired_deadline: bool = False,
) -> None:
    db = db_factory()
    try:
        fail_drawdev_full_job(
            db,
            job_id,
            lease_owner=lease_owner,
            error_message=message,
            allow_expired_deadline=allow_expired_deadline,
        )
    finally:
        db.close()


class _DrawDevJobNoLongerOwned(Exception):
    """This worker lost the job (reaped, cancelled or past its deadline) mid-run."""


def _vnext_project_status(snapshot: Dict[str, Any]) -> str:
    project = snapshot.get("project")
    if not isinstance(project, dict):
        return ""
    return str(project.get("status") or "")


async def _set_drawdev_phase(
    db_factory: Callable[[], Session],
    job_id: int,
    lease_owner: str,
    phase: str,
) -> bool:
    db = db_factory()
    try:
        if not set_drawdev_full_phase(
            db,
            job_id,
            lease_owner=lease_owner,
            phase=phase,
        ):
            return False
    finally:
        db.close()
    return await _record_drawdev_event(
        db_factory,
        job_id,
        lease_owner,
        {"type": "phase", "phase": phase},
    )


async def _execute_vnext_drawdev_full_job(
    db_factory: Callable[[], Session],
    job_id: int,
    *,
    lease_owner: str,
) -> None:
    """Run one existing workstation job through the isolated vNext API."""

    _job_type, payload, input_snapshot, user_id, user_name = _load_job_runtime(
        db_factory,
        job_id,
    )
    images = _payload_images(payload)
    started = time.perf_counter()
    saved_images_by_role: Dict[str, Dict[str, Any]] = {}
    saved_versions_by_role: Dict[str, str] = {}
    image_retry_after: Dict[str, float] = {}
    project_id = ""
    last_progress_key = ""
    last_progress_observation = 0.0
    progress_stage = ""
    stage_started_at = ""
    source_preview: Dict[str, Any] | None = None
    
    next_lease_renewal = time.monotonic() + VNEXT_LEASE_RENEW_SECONDS

    async def keep_lease() -> None:
        """Renew the short vNext lease; stop quietly once the job is no longer ours."""
        nonlocal next_lease_renewal
        if time.monotonic() < next_lease_renewal:
            return
        try:
            db = db_factory()
            try:
                renewed = renew_drawdev_full_lease(
                    db,
                    job_id,
                    lease_owner=lease_owner,
                    lease_seconds=VNEXT_LEASE_SECONDS,
                )
            finally:
                db.close()
        except Exception as exc:
            
            
            logger.warning(
                "event=job.vnext.lease_renew_failed job_id=%s error_type=%s",
                job_id,
                type(exc).__name__,
            )
            next_lease_renewal = time.monotonic() + VNEXT_LEASE_RETRY_SECONDS
            return
        if not renewed:
            raise _DrawDevJobNoLongerOwned()
        next_lease_renewal = time.monotonic() + VNEXT_LEASE_RENEW_SECONDS

    async def publish_progress(progress: Dict[str, Any] | None) -> None:
        nonlocal last_progress_key, last_progress_observation
        nonlocal progress_stage, stage_started_at, source_preview
        if not progress:
            return
        stable = {
            "stage": str(progress.get("stage") or ""),
            "current": int(progress.get("current") or 0),
            "total": int(progress.get("total") or 0),
            "message": str(progress.get("message") or ""),
        }
        if isinstance(progress.get("preview"), dict):
            source_preview = progress["preview"]
        if source_preview is not None:
            stable["preview"] = source_preview
        key = json.dumps(stable, ensure_ascii=False, sort_keys=True)
        if not stable["stage"] or not stable["message"]:
            return
        
        now = time.monotonic()
        if key == last_progress_key and now - last_progress_observation < 15:
            return
        observed_at = datetime.now().astimezone().isoformat()
        if stable["stage"] != progress_stage:
            progress_stage = stable["stage"]
            stage_started_at = observed_at
        last_progress_key = key
        last_progress_observation = now
        await _record_drawdev_event(
            db_factory,
            job_id,
            lease_owner,
            {
                "type": "progress",
                **stable,
                "updated_at": str(progress.get("updated_at") or observed_at),
                "stage_started_at": stage_started_at,
                "observed_at": observed_at,
            },
        )

    async def publish_snapshot_progress(snapshot: Dict[str, Any]) -> None:
        
        await keep_lease()
        await publish_progress(vnext_progress(snapshot))

    async def publish_snapshot_images(
        client: VNextClient,
        snapshot: Dict[str, Any],
        *,
        final: bool = False,
    ) -> None:
        for descriptor in current_versions(snapshot):
            role = str(descriptor["asset_id"])
            version_id = str(descriptor["version_id"])
            if saved_versions_by_role.get(role) == version_id:
                continue
            if not final and time.monotonic() < image_retry_after.get(role, 0):
                continue
            await keep_lease()
            try:
                raw = await client.version_image(project_id, role, version_id)
                rel_path, size = await asyncio.to_thread(storage.save_raw_image, raw, "png")
                saved_event = {
                    "type": "image",
                    "role": role,
                    "ok": True,
                    "path": rel_path,
                    "filename": f"{role}_0.png",
                    "size": size,
                    "attempts": int(descriptor.get("version_number") or 0),
                    "error": None,
                }
            except Exception:
                
                image_retry_after[role] = time.monotonic() + 10
                if not final:
                    continue
                saved_event = {
                    "type": "image",
                    "role": role,
                    "ok": False,
                    "path": "",
                    "filename": "",
                    "size": 0,
                    "attempts": int(descriptor.get("version_number") or 0),
                    "error": "图片保存失败",
                }
            if not await _record_drawdev_event(db_factory, job_id, lease_owner, saved_event):
                if saved_event.get("ok"):
                    _cleanup_progress_assets(
                        [str(saved_event["path"])], job_id=job_id, reason="fence_rejected",
                    )
                raise _DrawDevJobNoLongerOwned()
            previous = saved_images_by_role.get(role)
            saved_images_by_role[role] = saved_event
            if saved_event.get("ok"):
                saved_versions_by_role[role] = version_id
            if previous and previous.get("path") and previous["path"] != saved_event["path"]:
                _cleanup_progress_assets(
                    [str(previous["path"])], job_id=job_id, reason="version_replaced",
                )

    try:
        if not await _record_drawdev_event(
            db_factory,
            job_id,
            lease_owner,
            {"type": "phase", "phase": "prompts"},
        ):
            return

        await publish_progress({
            "stage": "planning.preparing", "current": 0, "total": 0,
            "message": "正在准备产品与参考图资料",
        })
        async with VNextClient() as client:
            project_id = await client.create_project(
                job_id=job_id,
                product_name=str(payload.get("product_name") or ""),
                dimensions=str(payload.get("dimensions") or ""),
                competitor_url=payload.get("competitor_url"),
            )
            db = db_factory()
            try:
                if not bind_drawdev_vnext_project(
                    db, job_id, lease_owner=lease_owner, project_id=project_id,
                ):
                    return
            finally:
                db.close()
            await client.upload_sources(project_id, job_id=job_id, images=images)
            await client.start_planning(project_id, job_id=job_id)
            planning = await client.wait_for_status(
                project_id,
                PLANNING_TERMINAL_STATUSES,
                timeout_seconds=VNEXT_PLANNING_TIMEOUT_SECONDS,
                on_snapshot=publish_snapshot_progress,
            )
            planning_status = _vnext_project_status(planning)
            if planning_status != "READY_TO_GENERATE":
                question = latest_user_question(planning)
                if planning_status == "WAITING_USER" and question:
                    message = f"vNext 需要补充信息：{question}"
                else:
                    message = vnext_failure_message(planning, phase="planning") or (
                        f"vNext 规划未完成（{planning_status or '未知状态'}）"
                    )
                raise VNextBridgeError(message)

            prompt_values = workstation_prompts(planning)
            if not prompt_values:
                raise VNextBridgeError("vNext 未返回可生成的图片规划。")
            metadata = workstation_metadata(planning)
            if not await _record_drawdev_event(
                db_factory,
                job_id,
                lease_owner,
                {
                    "type": "prompts",
                    "prompts": prompt_values,
                    "metadata": metadata,
                    "competitor_insights": "",
                },
            ):
                return

            if not await _set_drawdev_phase(
                db_factory,
                job_id,
                lease_owner,
                "images",
            ):
                return

            project = planning.get("project")
            plan_version = (
                int(project.get("current_plan_version") or 0)
                if isinstance(project, dict)
                else 0
            )
            if plan_version < 1:
                raise VNextBridgeError("vNext 未返回有效的方案版本。")
            await client.start_generation(
                project_id,
                job_id=job_id,
                plan_version=plan_version,
            )
            async def publish_generation_snapshot(snapshot: Dict[str, Any]) -> None:
                await publish_snapshot_progress(snapshot)
                await publish_snapshot_images(client, snapshot)

            final_snapshot = await client.wait_for_status(
                project_id,
                GENERATION_TERMINAL_STATUSES,
                timeout_seconds=VNEXT_GENERATION_TIMEOUT_SECONDS,
                on_snapshot=publish_generation_snapshot,
            )
            final_prompts = workstation_prompts(final_snapshot)
            if final_prompts:
                prompt_values = final_prompts
            final_metadata = workstation_metadata(final_snapshot)
            if any(final_metadata.values()):
                metadata = final_metadata
            if not await _record_drawdev_event(
                db_factory,
                job_id,
                lease_owner,
                {
                    "type": "prompts",
                    "prompts": prompt_values,
                    "metadata": metadata,
                    "competitor_insights": "",
                },
            ):
                return

            descriptors = current_versions(final_snapshot)
            await publish_progress(
                {
                    "stage": "portal.saving_images",
                    "current": 0,
                    "total": len(descriptors),
                    "message": f"正在安全保存图片 0/{len(descriptors)}",
                }
            )
            await publish_snapshot_images(client, final_snapshot, final=True)
            
            current_roles = {str(item["asset_id"]) for item in descriptors}
            saved_images_by_role = {
                role: item for role, item in saved_images_by_role.items() if role in current_roles
            }
            saved_count = sum(bool(item.get("ok")) for item in saved_images_by_role.values())
            await publish_progress({
                "stage": "portal.saving_images",
                "current": saved_count,
                "total": len(descriptors),
                "message": f"已保存图片 {saved_count}/{len(descriptors)}",
            })

        if not any(item.get("ok") for item in saved_images_by_role.values()):
            status = _vnext_project_status(final_snapshot)
            question = latest_user_question(final_snapshot)
            if status == "WAITING_USER" and question:
                message = question
            else:
                
                message = (
                    vnext_failure_message(final_snapshot, phase="generation")
                    or "本次没有可保存的图片"
                )
            raise VNextBridgeError(message)

        await keep_lease()
        if not await _set_drawdev_phase(
            db_factory,
            job_id,
            lease_owner,
            "persisting",
        ):
            return

        saved_images = [
            saved_images_by_role.get(
                str(prompt.get("role") or ""),
                {
                    "role": str(prompt.get("role") or ""),
                    "ok": False,
                    "path": "",
                    "filename": "",
                    "size": 0,
                    "error": "no durable image",
                    "attempts": 0,
                },
            )
            for prompt in prompt_values
        ]
        acc: Dict[str, Any] = {
            "batch_id": project_id,
            "images": [],
            "ok_count": sum(1 for item in saved_images if item.get("ok")),
            "_images_saved": saved_images,
            
            
            "_vnext_unresolved_assets": unresolved_assets(final_snapshot),
        }
        snapshot_images = input_snapshot.get("images")
        if isinstance(snapshot_images, list) and snapshot_images:
            acc["_input_images_saved"] = [
                item for item in snapshot_images if isinstance(item, dict)
            ]
        context: Dict[str, Any] = {
            "product_name": payload.get("product_name") or "",
            "dimensions": payload.get("dimensions") or "",
            "competitor_url": payload.get("competitor_url"),
            "analysis_en": "",
            "analysis_cn": "",
            "metadata": metadata,
            "competitor_insights": "",
            "competitor_insights_cn": "",
            "workflow": "vnext",
            "vnext_project_id": project_id,
        }
        persisted = await asyncio.to_thread(
            persist_drawdev_full_job_result,
            source_job_id=job_id,
            expected_lease_owner=lease_owner,
            acc=acc,
            prompts=prompt_values,
            context=context,
            input_images=images,
            uploader_id=user_id,
            uploader_name=user_name,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        if persisted is not None:
            return

        db = db_factory()
        try:
            still_owned = drawdev_full_job_is_owned(
                db,
                job_id,
                lease_owner=lease_owner,
            )
        finally:
            db.close()
        if still_owned:
            _fail_owned_drawdev_job(
                db_factory,
                job_id,
                lease_owner,
                "图片已生成，但保存到门户失败。" + VNEXT_RESULT_CHECK_HINT,
            )
    except _DrawDevJobNoLongerOwned:
        
        
        logger.warning("event=job.vnext.lease_lost job_id=%s", job_id)
    except VNextBridgeError as exc:
        message = str(exc).strip()
        message = f"{message}{VNEXT_RESULT_CHECK_HINT}"
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            message,
        )


async def _execute_drawdev_full_job(
    db_factory: Callable[[], Session],
    job_id: int,
    *,
    lease_owner: str,
) -> None:
    _job_type, payload, input_snapshot, user_id, user_name = _load_job_runtime(
        db_factory,
        job_id,
    )
    if payload.get("engine") == "vnext":
        if not vnext_bridge_enabled():
            _fail_owned_drawdev_job(
                db_factory,
                job_id,
                lease_owner,
                "测试版出图已暂停，请到「套图直出」用正式版重新发起。",
            )
            return
        await _execute_vnext_drawdev_full_job(
            db_factory,
            job_id,
            lease_owner=lease_owner,
        )
        return

    prompt_values: List[Dict[str, Any]] = []
    context: Dict[str, Any] = {
        "product_name": payload.get("product_name") or "",
        "dimensions": payload.get("dimensions") or "",
        "competitor_url": payload.get("competitor_url"),
        "analysis_en": "",
        "analysis_cn": "",
        "metadata": {},
        "competitor_insights": "",
        "competitor_insights_cn": "",
    }
    if not await _record_drawdev_event(
        db_factory,
        job_id,
        lease_owner,
        {"type": "phase", "phase": "prompts"},
    ):
        return
    prompt_error = ""
    prompt_stream = stream_draw_dev_prompts(
        product_name=context["product_name"],
        dimensions=context["dimensions"],
        input_images=_payload_images(payload),
        competitor_url=context["competitor_url"],
    )
    async for chunk in prompt_stream:
        for event in _decode_ndjson_events(chunk):
            event_type = event.get("type")
            if event_type == "analysis_en":
                context["analysis_en"] = event.get("text") or ""
            elif event_type == "analysis_cn":
                context["analysis_cn"] = event.get("text") or ""
            elif event_type == "prompts":
                prompt_values = [
                    {
                        "role": str(item.get("role") or ""),
                        "prompt_en": str(item.get("prompt_en") or ""),
                    }
                    for item in (event.get("prompts") or [])
                    if isinstance(item, dict) and item.get("role") and item.get("prompt_en")
                ]
                metadata = event.get("metadata")
                context["metadata"] = metadata if isinstance(metadata, dict) else {}
                context["competitor_insights"] = event.get("competitor_insights") or ""
            elif event_type == "metadata_cn":
                context["competitor_insights_cn"] = event.get("competitor_insights_cn") or ""
            elif event_type == "error" and not prompt_values:
                prompt_error = event.get("user_hint") or "提示词生成失败"
            if canonicalize_drawdev_event(event) is not None and not await _record_drawdev_event(
                db_factory,
                job_id,
                lease_owner,
                event,
            ):
                return

    if not prompt_values:
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            f"{prompt_error or '未能生成出图提示词'}，请重新发起。",
        )
        return

    db = db_factory()
    try:
        if not set_drawdev_full_phase(
            db,
            job_id,
            lease_owner=lease_owner,
            phase="images",
        ):
            return
    finally:
        db.close()
    if not await _record_drawdev_event(
        db_factory,
        job_id,
        lease_owner,
        {"type": "phase", "phase": "images"},
    ):
        return

    result_sink: Dict[str, Any] = {}
    saved_images_by_role: Dict[str, Dict[str, Any]] = {}
    image_error = ""
    image_stream = stream_draw_dev_images(
        input_images=_payload_images(payload),
        prompts=prompt_values,
        context=context,
        uploader_id=user_id,
        uploader_name=user_name,
        persist_result=False,
        rewrite_urls=False,
        result_sink=result_sink,
    )
    async for chunk in image_stream:
        for event in _decode_ndjson_events(chunk):
            event_type = event.get("type")
            if event_type == "image":
                image_started = time.perf_counter()
                try:
                    saved_event = await asyncio.to_thread(
                        persist_drawdev_progress_image,
                        event,
                    )
                except Exception:
                    canonical_image = canonicalize_drawdev_event({
                        "type": "image",
                        "attempts": event.get("attempts"),
                    }) or {}
                    saved_event = {
                        "type": "image",
                        "role": str(event.get("role") or "")[:128],
                        "ok": False,
                        "path": "",
                        "filename": "",
                        "size": 0,
                        "attempts": int(canonical_image.get("attempts") or 0),
                        "error": "图片保存失败",
                    }
                save_ms = int((time.perf_counter() - image_started) * 1000)
                logger.info(
                    "event=job.progress_image.saved job_id=%s role_len=%s ok=%s bytes=%s "
                    "save_ms=%s attempts=%s",
                    job_id,
                    len(str(saved_event.get("role") or "")),
                    saved_event["ok"],
                    saved_event["size"],
                    save_ms,
                    saved_event["attempts"],
                )
                if not await _record_drawdev_event(
                    db_factory,
                    job_id,
                    lease_owner,
                    saved_event,
                ):
                    if saved_event.get("ok") and saved_event.get("path"):
                        _cleanup_progress_assets(
                            [str(saved_event["path"])],
                            job_id=job_id,
                            reason="fence_rejected",
                        )
                    return
                saved_role = str(saved_event.get("role") or "")
                previous_saved = saved_images_by_role.get(saved_role)
                if (
                    previous_saved
                    and previous_saved.get("ok")
                    and previous_saved.get("path")
                    and previous_saved["path"] != (saved_event.get("path") or "")
                ):
                    _cleanup_progress_assets(
                        [str(previous_saved["path"])],
                        job_id=job_id,
                        reason="superseded",
                    )
                saved_images_by_role[saved_role] = saved_event
            elif event_type == "error":
                image_error = event.get("user_hint") or "图片生成失败"
                if not await _record_drawdev_event(
                    db_factory,
                    job_id,
                    lease_owner,
                    event,
                ):
                    return
            elif canonicalize_drawdev_event(event) is not None and not await _record_drawdev_event(
                db_factory,
                job_id,
                lease_owner,
                event,
            ):
                return

    acc = result_sink.get("acc")
    if not isinstance(acc, dict) or not any(
        event.get("ok") for event in saved_images_by_role.values()
    ):
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            f"{image_error or '本次没有生成成功的图片'}，请重新发起。",
        )
        return

    db = db_factory()
    try:
        if not set_drawdev_full_phase(
            db,
            job_id,
            lease_owner=lease_owner,
            phase="persisting",
        ):
            return
    finally:
        db.close()
    if not await _record_drawdev_event(
        db_factory,
        job_id,
        lease_owner,
        {"type": "phase", "phase": "persisting"},
    ):
        return

    snapshot_images = input_snapshot.get("images")
    if isinstance(snapshot_images, list) and snapshot_images:
        acc["_input_images_saved"] = [
            item for item in snapshot_images if isinstance(item, dict)
        ]
    acc["_images_saved"] = [
        saved_images_by_role.get(str(prompt.get("role") or ""), {
            "role": str(prompt.get("role") or ""),
            "ok": False,
            "path": "",
            "filename": "",
            "size": 0,
            "error": "no durable image",
            "attempts": 0,
        })
        for prompt in prompt_values
    ]

    persisted = await asyncio.to_thread(
        persist_drawdev_full_job_result,
        source_job_id=job_id,
        expected_lease_owner=lease_owner,
        acc=acc,
        prompts=prompt_values,
        context=context,
        input_images=result_sink.get("input_images") or _payload_images(payload),
        uploader_id=user_id,
        uploader_name=user_name,
        latency_ms=int(result_sink.get("latency_ms") or 0),
    )
    if persisted is not None:
        return

    db = db_factory()
    try:
        still_owned = drawdev_full_job_is_owned(db, job_id, lease_owner=lease_owner)
    finally:
        db.close()
    if still_owned:
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            "图片已生成，但保存结果失败。任务已停止，请重新发起。",
        )


async def _run_drawdev_full_job(
    db_factory: Callable[[], Session],
    job_id: int,
    *,
    lease_owner: str,
) -> None:
    db = db_factory()
    try:
        prepared = prepare_drawdev_full_execution(
            db,
            job_id,
            lease_owner=lease_owner,
        )
    finally:
        db.close()
    if not prepared:
        return

    timeout_seconds = DRAWDEV_EXECUTION_TIMEOUT_SECONDS
    engine = "legacy"
    try:
        
        
        _job_type, payload, _snapshot, _user_id, _user_name = _load_job_runtime(
            db_factory,
            job_id,
        )
        engine = "vnext" if payload.get("engine") == "vnext" else "legacy"
        timeout_seconds = _drawdev_full_execution_timeout_seconds(engine)
        await asyncio.wait_for(
            _execute_drawdev_full_job(
                db_factory,
                job_id,
                lease_owner=lease_owner,
            ),
            timeout=timeout_seconds,
        )
    except asyncio.CancelledError:
        logger.warning("event=job.execution.cancelled job_id=%s", job_id)
        raise
    except asyncio.TimeoutError:
        logger.warning(
            "event=job.execution.timeout job_id=%s timeout_s=%s",
            job_id,
            timeout_seconds,
        )
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            ("门户等待超过系统允许时限。" + VNEXT_RESULT_CHECK_HINT)
            if engine == "vnext"
            else "生成执行超过系统允许时限，任务已停止。请重新发起。",
            allow_expired_deadline=True,
        )
    except Exception as exc:
        exception_type = "".join(
            character
            for character in type(exc).__name__[:64]
            if character.isascii() and (character.isalnum() or character == "_")
        ) or "Exception"
        logger.error(
            "event=job.execution.exception job_id=%s exception_type=%s",
            job_id,
            exception_type,
        )
        _fail_owned_drawdev_job(
            db_factory,
            job_id,
            lease_owner,
            VNEXT_INTERRUPTED_MESSAGE
            if engine == "vnext"
            else "生成服务异常，任务已标记失败。请重新发起。",
        )


async def _execute_prompt_job(db_factory: Callable[[], Session], job_id: int) -> Tuple[bool, str]:
    job_type, payload, _input_snapshot, user_id, user_name = _load_job_runtime(
        db_factory,
        job_id,
    )
    if job_type == JOB_DRAWDEV_PROMPTS:
        stream = stream_draw_dev_prompts(
            product_name=payload.get("product_name") or "",
            dimensions=payload.get("dimensions") or "",
            input_images=_payload_images(payload),
            competitor_url=payload.get("competitor_url"),
        )
    elif job_type == JOB_DRAWDEV_IMAGES:
        stream = stream_draw_dev_images(
            input_images=_payload_images(payload),
            prompts=payload.get("prompts") or [],
            context=payload.get("context") or {},
            uploader_id=user_id,
            uploader_name=user_name,
        )
    else:
        raise ValueError(f"unsupported prompt gen job type: {job_type}")

    saw_error = False
    error_message = ""
    async for chunk in stream:
        text_value = chunk.decode("utf-8", "replace") if isinstance(chunk, bytes) else str(chunk)
        for line in text_value.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except Exception:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "error":
                saw_error = True
                error_message = event.get("user_hint") or event.get("message") or "prompt gen job failed"
            await _append_event(db_factory, job_id, event)
    return saw_error, error_message


async def run_prompt_gen_queue(
    db_factory: Optional[Callable[[], Session]] = None,
    *,
    poll_interval_seconds: float = 2.0,
    lane: str = LANE_SHARED,
) -> None:
    factory = db_factory or _db.SessionLocal
    owner = make_lease_owner()
    lease_seconds = VNEXT_LEASE_SECONDS if lane == LANE_VNEXT else DEFAULT_LEASE_SECONDS
    while True:
        db = factory()
        try:
            row = claim_next_prompt_job(
                db,
                lease_owner=owner,
                lease_seconds=lease_seconds,
                lane=lane,
            )
            waiting = row is None and has_queued_jobs(db, QUEUE_PROMPT_GEN, lane)
            job_id = int(row.id) if row is not None else 0
            job_type = row.job_type if row is not None else ""
        finally:
            db.close()

        if row is None:
            if not waiting:
                return
            await asyncio.sleep(poll_interval_seconds)
            continue

        if job_type == JOB_DRAWDEV_FULL:
            await _run_drawdev_full_job(
                factory,
                job_id,
                lease_owner=owner,
            )
            continue

        try:
            saw_error, error_message = await _execute_prompt_job(factory, job_id)
        except Exception as exc:
            db = factory()
            try:
                append_prompt_job_event(
                    db,
                    job_id,
                    {
                        "type": "error",
                        "error_type": "JOB_ERROR",
                        "message": str(exc)[:500] or "prompt gen job failed",
                    },
                )
                append_prompt_job_event(db, job_id, {"type": "done"})
                finish_prompt_job(db, job_id, status=STATUS_FAILED, error_message=str(exc)[:500])
            finally:
                db.close()
            continue

        db = factory()
        try:
            finish_prompt_job(
                db,
                job_id,
                status=STATUS_FAILED if saw_error else STATUS_SUCCEEDED,
                error_message=error_message,
            )
        finally:
            db.close()


def reap_stale_drawdev_full_jobs(
    db: Session,
    *,
    now: Optional[datetime] = None,
) -> int:
    """Fail stale durable DrawDev jobs without retrying or re-queuing them."""
    now = now or datetime.now()
    missing_deadline_cutoff = now - timedelta(
        seconds=min(DRAWDEV_EXECUTION_TIMEOUT_SECONDS, VNEXT_EXECUTION_TIMEOUT_SECONDS)
    )
    query = db.query(PromptGenJob).filter(
        PromptGenJob.job_type == JOB_DRAWDEV_FULL,
        PromptGenJob.status == STATUS_RUNNING,
        or_(
            PromptGenJob.deadline_at <= now,
            PromptGenJob.lease_expires_at.is_(None),
            PromptGenJob.lease_expires_at <= now,
            (
                PromptGenJob.deadline_at.is_(None)
                & (PromptGenJob.started_at <= missing_deadline_cutoff)
            ),
        ),
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update(skip_locked=True)
    rows = query.all()
    failed_rows = []
    failed_diagnostics = []
    for row in rows:
        missing_deadline = (
            row.started_at + timedelta(
                seconds=_drawdev_full_execution_timeout_seconds(drawdev_job_engine(row))
            )
            if row.started_at is not None
            else None
        )
        timed_out = bool(
            (row.deadline_at is not None and row.deadline_at <= now)
            or (
                row.deadline_at is None
                and missing_deadline is not None
                and missing_deadline <= now
            )
        )
        if (
            not timed_out
            and row.lease_expires_at is not None
            and row.lease_expires_at > now
        ):
            continue
        failed_diagnostics.append((
            "deadline" if timed_out else "lease",
            row.phase,
            row.lease_owner,
            row.lease_expires_at.isoformat() if row.lease_expires_at else "missing",
            _json_loads(row.input_snapshot_json, {}).get("vnext_project_id", ""),
        ))
        row.status = STATUS_FAILED
        row.phase = "failed"
        row.outcome = ""
        row.finished_at = now
        row.lease_owner = ""
        row.lease_expires_at = None
        row.notification_read_at = None
        row.error_message = (
            VNEXT_INTERRUPTED_MESSAGE
            if drawdev_job_engine(row) == "vnext"
            else (
                "生成执行超过系统允许时限，系统已安全停止。请重新发起。"
                if timed_out
                else "生成进程意外中断，系统已安全停止。请重新发起。"
            )
        )
        row.payload_json = "{}"
        failed_rows.append(row)
    if failed_rows:
        db.commit()
        for row, (reason, phase, owner, lease, project_id) in zip(failed_rows, failed_diagnostics):
            logger.warning(
                "event=job.reaper.failed job_id=%s user_id=%s reason=%s "
                "phase=%s lease_owner=%r lease_expires_at=%s project_id=%r",
                row.id, row.requested_by_id, reason, phase, owner, lease, project_id,
            )
    else:
        db.rollback()
    return len(failed_rows)


def prompt_gen_supervisor_tick(
    db_factory: Optional[Callable[[], Session]] = None,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    factory = db_factory or _db.SessionLocal
    db = factory()
    try:
        reaped = reap_stale_drawdev_full_jobs(db, now=now)
        cleaned = cleanup_dismissed_drawdev_assets(db, limit=20)
        queued = has_queued_jobs(db, QUEUE_PROMPT_GEN)
        return {"reaped": reaped, "cleaned": cleaned, "queued": queued}
    finally:
        db.close()


async def run_prompt_gen_supervisor(
    db_factory: Optional[Callable[[], Session]] = None,
    *,
    interval_seconds: float = 30.0,
) -> None:
    factory = db_factory or _db.SessionLocal
    while True:
        try:
            tick = prompt_gen_supervisor_tick(factory)
            if tick["queued"]:
                schedule_prompt_gen_worker(factory)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("event=supervisor.tick.failed")
        await asyncio.sleep(interval_seconds)


def schedule_prompt_gen_worker(db_factory: Optional[Callable[[], Session]] = None) -> bool:
    """Start whichever lane worker is not running; each exits once its lane is empty."""
    global _worker_task, _vnext_worker_task, _disabled_notice_shown
    if prompt_gen_worker_disabled():
        if not _disabled_notice_shown:
            _disabled_notice_shown = True
            print(f"[prompt_gen] {WORKER_DISABLED_ENV}=1,本进程不消费 prompt_gen_jobs 队列(开发机模式)")
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    with _worker_guard:
        start_shared = _worker_task is None or _worker_task.done()
        start_vnext = _vnext_worker_task is None or _vnext_worker_task.done()
        if not (start_shared or start_vnext):
            return False
        
        
        if not _worker_clock_is_sane(db_factory):
            return False
        if start_shared:
            _worker_task = loop.create_task(run_prompt_gen_queue(db_factory))
        if start_vnext:
            _vnext_worker_task = loop.create_task(
                run_prompt_gen_queue(db_factory, lane=LANE_VNEXT)
            )
        return True


def schedule_prompt_gen_supervisor(
    db_factory: Optional[Callable[[], Session]] = None,
) -> bool:
    global _supervisor_task, _disabled_notice_shown
    if prompt_gen_worker_disabled():
        if not _disabled_notice_shown:
            _disabled_notice_shown = True
            print(
                f"[prompt_gen] {WORKER_DISABLED_ENV}=1,"
                "本进程不运行 prompt_gen 队列巡检(开发机模式)"
            )
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    with _worker_guard:
        if _supervisor_task is not None and not _supervisor_task.done():
            return False
        _supervisor_task = loop.create_task(run_prompt_gen_supervisor(db_factory))
        return True
