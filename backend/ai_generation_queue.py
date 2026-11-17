"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, Optional, Union

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

import database as _db
from product_ops.models import ProductOpsAiGenerationJob
from prompt_gen.engine import drawdev_engine_clause
from prompt_gen.models import PromptGenJob


QUEUE_PRODUCT_OPS = "product_ops"
QUEUE_PROMPT_GEN = "prompt_gen"
QUEUE_TYPES = {QUEUE_PRODUCT_OPS, QUEUE_PROMPT_GEN}

PRIORITY_MANUAL = 10
PRIORITY_AUTO = 100

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

FINAL_STATUSES = {STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELLED}
DEFAULT_LEASE_SECONDS = 60 * 60
GLOBAL_ADVISORY_LOCK_KEY = 2026063000

LANE_SHARED = "shared"
LANE_VNEXT = "vnext"
LANES = {LANE_SHARED, LANE_VNEXT}

QueueJob = Union[ProductOpsAiGenerationJob, PromptGenJob]
logger = logging.getLogger(__name__)


def _model_for(queue_type: str):
    if queue_type == QUEUE_PRODUCT_OPS:
        return ProductOpsAiGenerationJob
    if queue_type == QUEUE_PROMPT_GEN:
        return PromptGenJob
    raise ValueError(f"unsupported AI generation queue type: {queue_type}")


def _try_claim_mutex(db: Session) -> bool:
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return True
    return bool(
        db.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": GLOBAL_ADVISORY_LOCK_KEY},
        ).scalar()
    )


def _check_lane(queue_type: str, lane: str) -> None:
    if lane not in LANES:
        raise ValueError(f"unsupported AI generation lane: {lane}")
    if lane == LANE_VNEXT and queue_type != QUEUE_PROMPT_GEN:
        raise ValueError("only prompt_gen has a vnext lane")


def _prompt_lane_clause(lane: str):
    return drawdev_engine_clause(
        PromptGenJob.input_snapshot_json,
        "vnext" if lane == LANE_VNEXT else "legacy",
    )


def _queued_query(db: Session, queue_type: str, lane: str = LANE_SHARED):
    model = _model_for(queue_type)
    query = db.query(model).filter(model.status == STATUS_QUEUED)
    if queue_type == QUEUE_PRODUCT_OPS:
        return query.order_by(model.priority.asc(), model.created_at.asc(), model.id.asc())
    
    
    query = query.filter(_prompt_lane_clause(lane))
    return query.order_by(model.created_at.asc(), model.id.asc())


def queue_positions(db: Session, queue_type: str) -> dict[int, int]:
    """Each queued job's place within the lane it will actually run in."""
    model = _model_for(queue_type)
    lanes = (LANE_SHARED, LANE_VNEXT) if queue_type == QUEUE_PROMPT_GEN else (LANE_SHARED,)
    positions: dict[int, int] = {}
    for lane in lanes:
        
        ids = _queued_query(db, queue_type, lane).with_entities(model.id).all()
        positions.update(
            {int(job_id): position for position, (job_id,) in enumerate(ids, start=1)}
        )
    return positions


def queue_position(db: Session, queue_type: str, job_id: int) -> int:
    return queue_positions(db, queue_type).get(int(job_id), 0)


def has_queued_jobs(db: Session, queue_type: str, lane: Optional[str] = None) -> bool:
    """Any queued job in this business queue; ``lane`` narrows it to one lane."""
    model = _model_for(queue_type)
    query = db.query(model.id).filter(model.status == STATUS_QUEUED)
    if lane is not None:
        _check_lane(queue_type, lane)
        if queue_type == QUEUE_PROMPT_GEN:
            query = query.filter(_prompt_lane_clause(lane))
    return query.first() is not None


def _active_running_exists(db: Session, now: datetime, lane: str = LANE_SHARED) -> bool:
    def running(model, *conditions) -> bool:
        return (
            db.query(model.id)
            .filter(model.status == STATUS_RUNNING, *conditions)
            .filter(or_(model.lease_expires_at.is_(None), model.lease_expires_at > now))
            .first()
        ) is not None

    if lane == LANE_VNEXT:
        return running(PromptGenJob, _prompt_lane_clause(LANE_VNEXT))
    return running(ProductOpsAiGenerationJob) or running(
        PromptGenJob, _prompt_lane_clause(LANE_SHARED)
    )


def _queued_row_for_update(
    db: Session,
    queue_type: str,
    job_id: int,
) -> Optional[QueueJob]:
    model = _model_for(queue_type)
    query = db.query(model).filter(model.id == int(job_id), model.status == STATUS_QUEUED)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    return query.first()


def claim_execution_slot(
    db: Session,
    *,
    queue_type: str,
    lease_owner: str,
    job_id: Optional[int] = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    deadline_seconds: Optional[int] = None,
    now: Optional[datetime] = None,
    lane: str = LANE_SHARED,
) -> Optional[QueueJob]:
    """Claim only the requesting business's local head when that lane's slot is free."""
    _model_for(queue_type)
    _check_lane(queue_type, lane)
    now = now or datetime.now()
    if not _try_claim_mutex(db):
        db.rollback()
        return None
    if _active_running_exists(db, now, lane):
        db.rollback()
        return None

    head = _queued_query(db, queue_type, lane).first()
    if head is None or (job_id is not None and int(head.id) != int(job_id)):
        db.rollback()
        return None

    row = _queued_row_for_update(db, queue_type, int(head.id))
    if row is None:
        db.rollback()
        return None

    row.status = STATUS_RUNNING
    row.started_at = now
    row.lease_owner = lease_owner
    row.lease_expires_at = now + timedelta(seconds=lease_seconds)
    if deadline_seconds is not None and hasattr(row, "deadline_at"):
        row.deadline_at = now + timedelta(seconds=deadline_seconds)
    row.attempts = int(row.attempts or 0) + 1
    row.error_message = ""
    db.commit()
    db.refresh(row)
    return row


def run_ai_generation_queue_maintenance(
    db_factory: Optional[Callable[[], Session]] = None,
) -> dict[str, int]:
    """Run terminal cleanup only; never enqueue or execute AI generation."""
    from product_ops.generation_queue import reap_stale_product_ops_jobs
    from prompt_gen.jobs import reap_stale_drawdev_full_jobs

    factory = db_factory or _db.SessionLocal
    db = factory()
    try:
        prompt_failed = reap_stale_drawdev_full_jobs(db)
        product_counts = reap_stale_product_ops_jobs(db)
        result = {"prompt_failed": prompt_failed, **product_counts}
        if any(result.values()):
            logger.warning(
                "event=ai_generation.maintenance.reaped prompt_failed=%s product_queued_failed=%s product_running_failed=%s",
                result["prompt_failed"],
                result["queued_failed"],
                result["running_failed"],
            )
        return result
    except Exception as exc:
        logger.exception(
            "event=ai_generation.maintenance.failed error_type=%s",
            exc.__class__.__name__,
        )
        raise
    finally:
        db.close()
