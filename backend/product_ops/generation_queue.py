"""Database-backed queue for Product Ops AI generation."""
from __future__ import annotations

import asyncio
import logging
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Awaitable, Callable, Optional, TypeVar, Union

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ai_generation_queue import (
    FINAL_STATUSES,
    GLOBAL_ADVISORY_LOCK_KEY,
    PRIORITY_AUTO,
    PRIORITY_MANUAL,
    QUEUE_PRODUCT_OPS,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    claim_execution_slot,
    queue_position,
)
from product_ops.models import ProductOpsAiGenerationJob, ProductOpsAiSkuState


SOURCE_MANUAL = "manual"
SOURCE_AUTO = "auto"

PRODUCT_OPS_EXECUTION_TIMEOUT_SECONDS = 10 * 60
PRODUCT_OPS_EXECUTION_LEASE_SECONDS = 15 * 60
PRODUCT_OPS_WAIT_LEASE_SECONDS = 90

ADVISORY_LOCK_KEY = GLOBAL_ADVISORY_LOCK_KEY
logger = logging.getLogger("product_ops.generation_queue")

T = TypeVar("T")


@dataclass(frozen=True)
class ProductOpsExecutionContext:
    job_id: int
    lease_owner: str
    deadline_at: datetime


class _WaitingJobEnded(RuntimeError):
    pass


def _priority_for_source(source: str) -> int:
    return PRIORITY_MANUAL if source == SOURCE_MANUAL else PRIORITY_AUTO


def make_lease_owner(prefix: str = "product-ops-ai") -> str:
    host = socket.gethostname() or "host"
    return f"{prefix}:{host}:{uuid.uuid4().hex[:12]}"


def enqueue_generation_job(
    db: Session,
    *,
    sku: str,
    source: str,
    requested_by_id: Optional[int],
    requested_by_name: str,
    group_id: Optional[int] = None,
    lease_owner: str = "",
    wait_lease_seconds: int = PRODUCT_OPS_WAIT_LEASE_SECONDS,
    now: Optional[datetime] = None,
) -> ProductOpsAiGenerationJob:
    now = now or datetime.now()
    source = source if source in {SOURCE_MANUAL, SOURCE_AUTO} else SOURCE_MANUAL
    job = ProductOpsAiGenerationJob(
        sku=sku,
        source=source,
        priority=_priority_for_source(source),
        status=STATUS_QUEUED,
        requested_by_id=requested_by_id,
        requested_by_name=requested_by_name or "",
        group_id=group_id,
        lease_owner=lease_owner,
        lease_expires_at=(
            now + timedelta(seconds=wait_lease_seconds)
            if lease_owner
            else None
        ),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    logger.info(
        "event=product_ops.job.enqueued job_id=%s sku=%s source=%s user_id=%s",
        job.id,
        job.sku,
        job.source,
        job.requested_by_id,
    )
    return job


def renew_waiting_lease(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    lease_seconds: int = PRODUCT_OPS_WAIT_LEASE_SECONDS,
    now: Optional[datetime] = None,
) -> bool:
    now = now or datetime.now()
    row = (
        db.query(ProductOpsAiGenerationJob)
        .filter(
            ProductOpsAiGenerationJob.id == int(job_id),
            ProductOpsAiGenerationJob.status == STATUS_QUEUED,
            ProductOpsAiGenerationJob.lease_owner == lease_owner,
        )
        .first()
    )
    if row is None:
        db.rollback()
        return False
    row.lease_expires_at = now + timedelta(seconds=lease_seconds)
    db.commit()
    return True


def claim_next_generation_job(
    db: Session,
    *,
    lease_owner: str,
    lease_seconds: int = PRODUCT_OPS_EXECUTION_LEASE_SECONDS,
    deadline_seconds: int = PRODUCT_OPS_EXECUTION_TIMEOUT_SECONDS,
    now: Optional[datetime] = None,
) -> Optional[ProductOpsAiGenerationJob]:
    job = claim_execution_slot(
        db,
        queue_type=QUEUE_PRODUCT_OPS,
        lease_owner=lease_owner,
        lease_seconds=lease_seconds,
        deadline_seconds=deadline_seconds,
        now=now,
    )
    return job if isinstance(job, ProductOpsAiGenerationJob) else None


def claim_generation_job_if_next(
    db: Session,
    *,
    job_id: int,
    lease_owner: str,
    lease_seconds: int = PRODUCT_OPS_EXECUTION_LEASE_SECONDS,
    deadline_seconds: int = PRODUCT_OPS_EXECUTION_TIMEOUT_SECONDS,
    now: Optional[datetime] = None,
) -> Optional[ProductOpsAiGenerationJob]:
    queued = (
        db.query(ProductOpsAiGenerationJob)
        .filter(
            ProductOpsAiGenerationJob.id == int(job_id),
            ProductOpsAiGenerationJob.status == STATUS_QUEUED,
        )
        .first()
    )
    if queued is None or queued.lease_owner not in {"", lease_owner}:
        db.rollback()
        return None
    job = claim_execution_slot(
        db,
        queue_type=QUEUE_PRODUCT_OPS,
        job_id=job_id,
        lease_owner=lease_owner,
        lease_seconds=lease_seconds,
        deadline_seconds=deadline_seconds,
        now=now,
    )
    return job if isinstance(job, ProductOpsAiGenerationJob) else None


def cancel_generation_job(
    db: Session,
    job_id: int,
    *,
    now: Optional[datetime] = None,
) -> ProductOpsAiGenerationJob:
    """管理台手工取消:只允许 queued,或租约已过期的 running(宿主进程已死的孤儿)。

    租约未过期的 running 拒绝——执行协程无法从这里终止,标了取消也会在跑完时被
    finish 覆写,不如诚实拒绝,让管理员等它结束或等租约过期。
    """
    now = now or datetime.now()
    query = db.query(ProductOpsAiGenerationJob).filter(
        ProductOpsAiGenerationJob.id == int(job_id)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name not in {"sqlite"}:
        query = query.with_for_update()
    row = query.first()
    if row is None:
        raise LookupError("出图任务不存在")
    cancellable = row.status == STATUS_QUEUED or (
        row.status == STATUS_RUNNING
        and (row.lease_expires_at is None or row.lease_expires_at <= now)
    )
    if not cancellable:
        raise ValueError("只能取消排队中的任务,或租约已过期的孤儿任务;执行中的请等它结束或租约过期")
    return finish_generation_job(db, row, status=STATUS_CANCELLED, error_message="管理员手工取消", now=now)


def generation_queue_position(db: Session, job_id: int) -> int:
    return queue_position(db, QUEUE_PRODUCT_OPS, job_id)


def finish_generation_job(
    db: Session,
    job: Union[int, ProductOpsAiGenerationJob],
    *,
    status: str,
    error_message: str = "",
    now: Optional[datetime] = None,
) -> ProductOpsAiGenerationJob:
    if status not in FINAL_STATUSES:
        raise ValueError("queue job final status must be succeeded, failed, or cancelled")
    row = (
        db.query(ProductOpsAiGenerationJob).filter(ProductOpsAiGenerationJob.id == job).first()
        if isinstance(job, int)
        else job
    )
    if row is None:
        raise LookupError("queue job not found")
    row.status = status
    row.finished_at = now or datetime.now()
    row.lease_owner = ""
    row.lease_expires_at = None
    row.error_message = (error_message or "")[:2000]
    db.commit()
    db.refresh(row)
    return row


def finish_owned_generation_job(
    db: Session,
    job_id: int,
    *,
    lease_owner: str,
    status: str,
    error_message: str = "",
    now: Optional[datetime] = None,
) -> bool:
    if status not in FINAL_STATUSES:
        raise ValueError("queue job final status must be succeeded, failed, or cancelled")
    now = now or datetime.now()
    query = db.query(ProductOpsAiGenerationJob).filter(
        ProductOpsAiGenerationJob.id == int(job_id)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        query = query.with_for_update()
    row = query.first()
    if (
        row is None
        or row.status != STATUS_RUNNING
        or row.lease_owner != lease_owner
        or (
            status == STATUS_SUCCEEDED
            and row.deadline_at is not None
            and row.deadline_at <= now
        )
    ):
        db.rollback()
        logger.warning(
            "event=product_ops.job.finish_rejected job_id=%s status=%s reason=stale_owner",
            job_id,
            status,
        )
        return False
    row.status = status
    row.finished_at = now
    row.lease_owner = ""
    row.lease_expires_at = None
    row.error_message = (error_message or "")[:2000]
    db.commit()
    return True


def reap_stale_product_ops_jobs(
    db: Session,
    *,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    now = now or datetime.now()
    queued_query = db.query(ProductOpsAiGenerationJob).filter(
        ProductOpsAiGenerationJob.status == STATUS_QUEUED,
        or_(
            ProductOpsAiGenerationJob.lease_expires_at.is_(None),
            ProductOpsAiGenerationJob.lease_expires_at <= now,
        ),
    )
    running_query = db.query(ProductOpsAiGenerationJob).filter(
        ProductOpsAiGenerationJob.status == STATUS_RUNNING,
        or_(
            ProductOpsAiGenerationJob.deadline_at <= now,
            ProductOpsAiGenerationJob.lease_expires_at.is_(None),
            ProductOpsAiGenerationJob.lease_expires_at <= now,
        ),
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        queued_query = queued_query.with_for_update(skip_locked=True)
        running_query = running_query.with_for_update(skip_locked=True)
    queued_rows = queued_query.all()
    running_rows = running_query.all()
    for row in queued_rows:
        row.status = STATUS_FAILED
        row.finished_at = now
        row.lease_owner = ""
        row.lease_expires_at = None
        row.error_message = "任务提交进程意外中断，任务未开始，请重新发起。"
    for row in running_rows:
        row.status = STATUS_FAILED
        row.finished_at = now
        row.lease_owner = ""
        row.lease_expires_at = None
        row.error_message = "生成进程意外中断，任务已安全停止，请重新发起。"
    db.flush()
    for row in [*queued_rows, *running_rows]:
        newer_active = (
            db.query(ProductOpsAiGenerationJob.id)
            .filter(
                ProductOpsAiGenerationJob.sku == row.sku,
                ProductOpsAiGenerationJob.id != row.id,
                ProductOpsAiGenerationJob.status.in_((STATUS_QUEUED, STATUS_RUNNING)),
            )
            .first()
        )
        if newer_active is not None:
            continue
        state = (
            db.query(ProductOpsAiSkuState)
            .filter(ProductOpsAiSkuState.sku == row.sku)
            .first()
        )
        if state is not None and state.status in {"queued", "generating"}:
            state.status = "failed"
            state.last_error = row.error_message
            state.last_error_at = now
            state.auto_finished_at = now
    if queued_rows or running_rows:
        db.commit()
        for row in queued_rows:
            logger.warning(
                "event=product_ops.job.reaped job_id=%s sku=%s phase=queued",
                row.id,
                row.sku,
            )
        for row in running_rows:
            logger.warning(
                "event=product_ops.job.reaped job_id=%s sku=%s phase=running",
                row.id,
                row.sku,
            )
    else:
        db.rollback()
    return {
        "queued_failed": len(queued_rows),
        "running_failed": len(running_rows),
    }


def _finish_quietly(
    db_factory: Callable[[], Session],
    job_id: int,
    *,
    lease_owner: str,
    status: str,
    error_message: str = "",
) -> None:
    """尽力写终态、自身绝不抛错(取消/异常路径专用,避免掩盖原始异常)。"""
    try:
        db = db_factory()
        try:
            query = db.query(ProductOpsAiGenerationJob).filter(
                ProductOpsAiGenerationJob.id == int(job_id)
            )
            bind = db.get_bind()
            if bind is not None and bind.dialect.name != "sqlite":
                query = query.with_for_update()
            row = query.first()
            if (
                row is None
                or row.status != STATUS_QUEUED
                or row.lease_owner != lease_owner
            ):
                db.rollback()
                return
            finish_generation_job(
                db,
                row,
                status=status,
                error_message=error_message,
            )
        finally:
            db.close()
    except Exception:
        pass


def _finish_owned_quietly(
    db_factory: Callable[[], Session],
    job_id: int,
    *,
    lease_owner: str,
    status: str,
    error_message: str = "",
) -> None:
    try:
        db = db_factory()
        try:
            finish_owned_generation_job(
                db,
                job_id,
                lease_owner=lease_owner,
                status=status,
                error_message=error_message,
            )
        finally:
            db.close()
    except Exception:
        logger.exception(
            "event=product_ops.job.finish_error job_id=%s status=%s",
            job_id,
            status,
        )


async def run_with_generation_queue(
    db_factory: Callable[[], Session],
    *,
    sku: str,
    source: str,
    requested_by_id: Optional[int],
    requested_by_name: str,
    execute: Callable[[ProductOpsExecutionContext], Awaitable[T]],
    on_event: Optional[Callable[[dict], None]] = None,
    poll_interval_seconds: float = 2.0,
    lease_owner: Optional[str] = None,
    group_id: Optional[int] = None,
    execution_timeout_seconds: float = PRODUCT_OPS_EXECUTION_TIMEOUT_SECONDS,
) -> T:
    owner = lease_owner or make_lease_owner()
    db = db_factory()
    try:
        job = enqueue_generation_job(
            db,
            sku=sku,
            source=source,
            requested_by_id=requested_by_id,
            requested_by_name=requested_by_name,
            group_id=group_id,
            lease_owner=owner,
        )
        job_id = int(job.id)
        position = generation_queue_position(db, job_id)
    finally:
        db.close()

    
    
    
    try:
        if on_event:
            on_event({"type": "queued", "jobId": job_id, "source": source, "position": position})

        while True:
            db = db_factory()
            try:
                renewed = renew_waiting_lease(db, job_id, lease_owner=owner)
                if not renewed:
                    terminal = (
                        db.query(ProductOpsAiGenerationJob)
                        .filter(ProductOpsAiGenerationJob.id == job_id)
                        .first()
                    )
                    if terminal is None:
                        raise _WaitingJobEnded("排队任务不存在，请重新发起。")
                    if terminal.status == STATUS_CANCELLED:
                        raise _WaitingJobEnded("排队任务已取消。")
                    if terminal.status == STATUS_FAILED:
                        raise _WaitingJobEnded(
                            terminal.error_message or "排队任务已失败，请重新发起。"
                        )
                    if terminal.status == STATUS_SUCCEEDED:
                        raise _WaitingJobEnded("任务已经结束。")
                    raise _WaitingJobEnded("排队任务所有权已变化，请重新发起。")
                claimed = claim_generation_job_if_next(
                    db,
                    job_id=job_id,
                    lease_owner=owner,
                    lease_seconds=PRODUCT_OPS_EXECUTION_LEASE_SECONDS,
                    deadline_seconds=execution_timeout_seconds,
                )
                position = 0 if claimed is not None else generation_queue_position(db, job_id)
            finally:
                db.close()

            if claimed is not None:
                break
            if on_event:
                on_event({
                    "type": "queued",
                    "jobId": job_id,
                    "source": source,
                    "position": position,
                })
            await asyncio.sleep(poll_interval_seconds)
    except _WaitingJobEnded as exc:
        raise RuntimeError(str(exc)) from exc
    except BaseException as exc:
        wait_message = "排队进程异常中断，任务未开始，请重新发起。"
        _finish_quietly(
            db_factory,
            job_id,
            lease_owner=owner,
            status=STATUS_CANCELLED if isinstance(exc, asyncio.CancelledError) else STATUS_FAILED,
            error_message=""
            if isinstance(exc, asyncio.CancelledError)
            else wait_message,
        )
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise RuntimeError(wait_message) from exc

    try:
        deadline_at = claimed.deadline_at or (
            (claimed.started_at or datetime.now())
            + timedelta(seconds=execution_timeout_seconds)
        )
        context = ProductOpsExecutionContext(
            job_id=job_id,
            lease_owner=owner,
            deadline_at=deadline_at,
        )
        result = await asyncio.wait_for(
            execute(context),
            timeout=execution_timeout_seconds,
        )
    except asyncio.CancelledError:
        _finish_owned_quietly(
            db_factory,
            job_id,
            lease_owner=owner,
            status=STATUS_CANCELLED,
        )
        raise
    except asyncio.TimeoutError as exc:
        message = f"生成执行超过 {execution_timeout_seconds:g} 秒，任务已安全停止，请重新发起。"
        logger.warning(
            "event=product_ops.job.timeout job_id=%s timeout_s=%s",
            job_id,
            execution_timeout_seconds,
        )
        _finish_owned_quietly(
            db_factory,
            job_id,
            lease_owner=owner,
            status=STATUS_FAILED,
            error_message=message,
        )
        raise RuntimeError(message) from exc
    except Exception as exc:
        message = "生成服务异常，任务已安全停止，请重新发起。"
        _finish_owned_quietly(
            db_factory,
            job_id,
            lease_owner=owner,
            status=STATUS_FAILED,
            error_message=message,
        )
        raise RuntimeError(message) from exc

    db = db_factory()
    try:
        row = (
            db.query(ProductOpsAiGenerationJob)
            .filter(ProductOpsAiGenerationJob.id == job_id)
            .first()
        )
        if row is None or row.status != STATUS_SUCCEEDED:
            if not finish_owned_generation_job(
                db,
                job_id,
                lease_owner=owner,
                status=STATUS_SUCCEEDED,
            ):
                raise RuntimeError("生成结果已过期，系统已拒绝保存，请重新发起。")
    finally:
        db.close()
    return result
