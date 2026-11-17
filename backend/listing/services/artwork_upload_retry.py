"""Scheduler-only retry of durable artwork uploads; never creates a new batch."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import os


logger = logging.getLogger(__name__)
LOCK_KEY = 71240918
BATCH_LIMIT = 5


def _enabled():
    return (os.environ.get("PORTAL_PROCESS_ROLE") == "scheduler"
            and os.environ.get("LISTING_ARTWORK_RETRY_DISABLED") != "1")


def _now():
    return datetime.now(timezone.utc)


def _portal_engine():
    from database import engine
    return engine


@contextmanager
def _exclusive(engine):
    from sqlalchemy import text
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar())
        connection.commit()  
        yield acquired
    finally:
        try:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
                connection.commit()
        except Exception:
            connection.invalidate()  
            logger.exception("event=listing.artwork_retry.unlock_failed")
        finally:
            connection.close()


def _operator_authorized(operator_user_id):
    if isinstance(operator_user_id, bool):
        return False
    try:
        uid = int(operator_user_id)
    except (TypeError, ValueError):
        return False
    if uid <= 0 or str(uid) != str(operator_user_id):
        return False
    from auth.models import User
    from auth.utils import is_admin
    from database import SessionLocal
    from portal.router import get_user_visible_menu_keys
    with SessionLocal() as db:
        user = db.get(User, uid)
        return bool(user and user.is_active and (
            is_admin(user) or {"listing", "listing_artwork"} & set(get_user_visible_menu_keys(user, db) or [])
        ))


def _due(batch, now):
    if batch.get("status") not in {"pending", "retry_wait", "running"}:
        return False
    value = batch.get("next_attempt_at")
    if not value:
        return True
    timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("retry timestamp must include timezone")
    return timestamp <= now


def _retry(cache, path, batch, error):
    delay = min(60, 5 * 2 ** min(max(batch["attempts"] - 1, 0), 4))
    batch.update(status="retry_wait", error=error,
                 next_attempt_at=(_now() + timedelta(minutes=delay)).isoformat())
    cache.write_manifest(path, batch)


def _process(cache, path):
    batch = cache.load_batch(path)
    if not _due(batch, _now()):
        return "skipped"
    batch["attempts"] = int(batch.get("attempts") or 0) + 1
    batch.update(status="running", updated_at=_now().isoformat())
    cache.write_manifest(path, batch)
    try:
        metadata = batch.get("metadata") or {}
        if not _operator_authorized(metadata.get("operator_user_id")):
            batch.update(status="conflict", error="原上传账号已失效或不再有美工上传权限", next_attempt_at=None)
            cache.write_manifest(path, batch)
            return "conflict"
        files = cache.load_files(path, batch)
        from listing.db import get_db_engine
        from listing.services.artwork_upload import process_upload

        def checkpoint(updated):
            if updated is not batch:
                batch.clear()
                batch.update(updated)
            cache.write_manifest(path, batch)

        result = process_upload(
            batch["sku"], files, engine=get_db_engine(),
            designer=metadata.get("designer"), operator=metadata.get("operator"),
            operator_user_id=metadata["operator_user_id"],
            detail_base_url=metadata.get("detail_base_url") or "",
            image_completed_sets=metadata.get("image_completed_sets"),
            revision=metadata.get("revision", False), revision_note=metadata.get("revision_note") or "",
            group_id=metadata.get("group_id"), retry_batch=batch,
            local_delivery=True,
            retry_checkpoint=checkpoint,
        )
        if result.get("ok"):
            batch.update(status="completed", completed_at=_now().isoformat(), error=None, next_attempt_at=None)
            cache.write_manifest(path, batch)
        elif result.get("retry_conflict") or result.get("invalid"):
            batch.update(status="conflict", error=result.get("error") or "任务资料已变化，请人工核对", next_attempt_at=None)
            cache.write_manifest(path, batch)
        else:
            _retry(cache, path, batch, result.get("error") or "图床上传暂未完成，将自动重试")
    except ValueError:
        batch.update(status="conflict", error="缓存图片或批次资料校验失败，请人工核对", next_attempt_at=None)
        cache.write_manifest(path, batch)
    except Exception as exc:
        _retry(cache, path, batch, f"自动补传暂未完成（{type(exc).__name__}），将重试")
    return batch["status"]


def _recover_confirmations():
    from listing.db import get_db_engine
    from listing.services.artwork_delivery_review import recover_pending_deliveries
    try:
        return recover_pending_deliveries(get_db_engine(), limit=BATCH_LIMIT)
    except Exception:
        logger.exception("event=listing.artwork_retry.confirmation_recovery_failed")
        return 0


def _recover_notices():
    from listing.db import get_db_engine
    from listing.services.artwork_delivery_notice_retry import recover_pending_notices
    try:
        return recover_pending_notices(get_db_engine(), limit=BATCH_LIMIT)
    except Exception:
        logger.exception("event=listing.artwork_retry.notice_recovery_failed")
        return 0


def run_job():
    
    if not _enabled():
        return {"skipped": "disabled_or_role"}
    from listing.services import artwork_upload_cache as cache
    engine = _portal_engine()
    if engine is None or engine.dialect.name != "postgresql":
        return {"skipped": "postgresql_required"}
    counts = {"completed": 0, "retry_wait": 0, "conflict": 0, "skipped": 0, "invalid": 0}
    with _exclusive(engine) as acquired:
        if not acquired:
            return {"skipped": "locked"}
        recovered = _recover_confirmations()
        notices_sent = _recover_notices()
        try:
            cache.cache_root()
        except (ValueError, OSError):
            result = {"skipped": "cache_unavailable", "confirmationsRecovered": recovered}
            if notices_sent:
                result["requesterNoticesSent"] = notices_sent
            return result
        for index, path in enumerate(cache.iter_pending_batches(limit=BATCH_LIMIT)):
            if index >= BATCH_LIMIT:
                break
            try:
                status = _process(cache, path)
            except (ValueError, OSError):
                status = "invalid"
                logger.warning("event=listing.artwork_retry.cache_unreadable")
            counts[status] += 1
    if recovered:
        counts["confirmationsRecovered"] = recovered
    if notices_sent:
        counts["requesterNoticesSent"] = notices_sent
    return counts


def register_scheduled_job(*, startup=True, quiet=False):
    if not _enabled():
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_LISTING_ARTWORK_UPLOAD_RETRY, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_LISTING_ARTWORK_UPLOAD_RETRY),
                             run_job, startup=startup, quiet=quiet)
