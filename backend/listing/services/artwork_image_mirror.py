"""Durable, scheduler-only COS/CDN mirrors of already delivered local images.

The queue never changes business URLs, deliveries, performance or original files.
Enqueue failure is a warning: it cannot revoke a successful local delivery.
"""
from contextlib import contextmanager
import hashlib
import heapq
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path
import re
import time

from PIL import Image

import local_image_store as store


logger = logging.getLogger(__name__)
ROOT = store.BACKEND_DIR / "artwork_uploads" / ".superbed-mirror"
BATCH_LIMIT = 5


NETWORK_TIMEOUT = (20, 20)


def _enabled():
    return (os.environ.get("PORTAL_PROCESS_ROLE") == "scheduler"
            and os.environ.get("LISTING_ARTWORK_RETRY_DISABLED") != "1")


def _source(public_url, local_path=None, *, verify=False):
    path = store.local_product_path(public_url)
    if path is None:
        raise ValueError("local_image_missing_or_untrusted")
    path = path.resolve(strict=True)
    if local_path is not None and Path(local_path).resolve(strict=True) != path:
        raise ValueError("local_image_path_mismatch")
    digest = path.stem
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or path.stat().st_size > store.MAX_BYTES:
        raise ValueError("local_image_fingerprint_invalid")
    if verify:
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                raise ValueError("local_image_hash_mismatch")
    public = store.URL_PREFIX + path.relative_to(store.IMAGE_ROOT.resolve()).as_posix()
    return path, digest, public


def _path(kind, digest):
    return ROOT / kind / digest[:2] / f"{digest}.json"


@contextmanager
def _lock(path, *, wait=False):
    
    
    import fcntl
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        locked = False
        try:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
                locked = True
            except BlockingIOError:
                pass
            yield locked
        finally:
            if locked:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _load(path, digest):
    with path.open(encoding="utf-8") as handle:
        row = json.loads(handle.read(16 * 1024))
    if (not isinstance(row, dict) or row.get("version") != 1 or row.get("sha256") != digest
            or not isinstance(row.get("public_url"), str)
            or row.get("status") not in {"pending", "running", "retry_wait", "completed", "blocked"}
            or type(row.get("size")) is not int or not 0 < row["size"] <= store.MAX_BYTES
            or (row.get("status") == "completed" and not _bed_url(row.get("mirror_url")))):
        raise ValueError("invalid_mirror_record")
    return row


def _write(path, row):
    store._write_atomic(path, json.dumps(row, ensure_ascii=False, allow_nan=False).encode())


def _already_queued(digest, public):
    
    
    for kind in ("completed", "pending", "completed"):
        try:
            row = _load(_path(kind, digest), digest)
        except FileNotFoundError:
            continue
        if (row["public_url"] == public
                and row.get("status") in {"pending", "retry_wait", "running", "completed"}):
            if row["status"] == "completed":
                from listing.services.image_cos import is_cos_url
                if not is_cos_url(row.get("mirror_url")):
                    continue
            return True
    return False


def enqueue(public_url, local_path, content_type):
    """Persist a hash-deduplicated request; derive MIME from the actual file."""
    try:
        path, digest, public = _source(public_url, local_path, verify=True)
        if _already_queued(digest, public):
            return True
        with _lock(ROOT / "locks" / digest[:2] / f"{digest}.lock") as locked:
            if not locked:
                if _already_queued(digest, public):
                    return True
                logger.warning("event=listing.artwork_mirror.enqueue_busy")
                return False
            if _already_queued(digest, public):
                return True
            previous = {}
            try:
                receipt = _load(_path("completed", digest), digest)
                if receipt["public_url"] == public:
                    previous["previous_mirror_url"] = receipt.get("mirror_url")
            except FileNotFoundError:
                pass
            now = time.time()
            _write(_path("pending", digest), {
                **previous,
                "version": 1, "sha256": digest, "public_url": public,
                "size": path.stat().st_size, "content_type": store.image_info(path)[1],
                "status": "pending", "attempts": 0,
                "created_at": now, "updated_at": now, "next_attempt_at": now,
            })
        return True
    except Exception as exc:
        logger.warning("event=listing.artwork_mirror.enqueue_failed error_type=%s", type(exc).__name__)
        return False


def _bed_url(value):
    from listing.services.artwork_upload_cache import _public_image_url
    return _public_image_url(value)


def get_mirror_url(public_url):
    """Return only a durable successful mirror, without uploading or querying DB."""
    try:
        _file, digest, public = _source(public_url)
        for kind in ("completed", "pending", "completed"):
            path = _path(kind, digest)
            try:
                row = _load(path, digest)
            except FileNotFoundError:
                continue
            if row.get("status") == "completed" and row["public_url"] == public:
                from listing.services.image_cos import is_cos_url
                url = _bed_url(row.get("mirror_url"))
                if is_cos_url(url):
                    return url
    except (OSError, ValueError, TypeError):
        pass
    return None


def enqueue_delivery(items):
    """Queue a committed local delivery; mirror trouble never revokes delivery."""
    result = {"mirror_pending": False, "mirror_warning": None}
    try:
        for item in items:
            url = item["superbed_url"]
            if not enqueue(url, item.get("local_path"), item.get("mime_type")):
                result["mirror_warning"] = "交图已登记，COS/CDN同步任务暂未登记，请联系管理员核查"
            result["mirror_pending"] |= not bool(get_mirror_url(url))
    except Exception:
        logger.warning("event=listing.artwork_mirror.delivery_enqueue_failed")
        result.update(mirror_pending=True,
                      mirror_warning="交图已登记，COS/CDN同步暂未安排，请联系管理员核查")
    return result


def recover_committed_delivery(engine, sku):
    """Called only after a real delivery receipt; read that SKU, never scan DB."""
    try:
        from sqlalchemy import text
        from listing.constants import LISTING_PRODUCT_IMAGES_TABLE
        with engine.connect() as connection:
            rows = connection.execute(text(
                f"SELECT image_url, content_type FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                "WHERE sku=:sku AND image_type='artwork' AND provider='local' AND status='success'"
            ), {"sku": sku}).mappings().all()
        return enqueue_delivery([{
            "superbed_url": row["image_url"],
            "local_path": store.local_product_path(row["image_url"]),
            "mime_type": row["content_type"],
        } for row in rows])
    except Exception:
        logger.warning("event=listing.artwork_mirror.delivery_recovery_failed")
        return {"mirror_pending": True,
                "mirror_warning": "交图已登记，COS/CDN同步暂未安排，请联系管理员核查"}


def _archive(path, row, kind):
    _write(path, row)
    target = _path(kind, row["sha256"])
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, target)  


def _process(path, row):
    digest = row["sha256"]
    with _lock(ROOT / "locks" / digest[:2] / f"{digest}.lock") as locked:
        if not locked:
            return "locked"
        row = _load(path, digest)
        if row.get("status") == "completed":
            _archive(path, row, "completed")
            return "completed"
        if row.get("status") == "blocked":
            _archive(path, row, "blocked")
            return "blocked"
        if float(row.get("next_attempt_at") or 0) > time.time():
            return "skipped"
        row.update(status="running", attempts=int(row.get("attempts") or 0) + 1,
                   updated_at=time.time(), next_attempt_at=time.time() + 300)
        _write(path, row)
    try:
        source, actual_digest, public = _source(row["public_url"], verify=True)
        if actual_digest != digest or public != row["public_url"] or source.stat().st_size != row["size"]:
            raise ValueError("local_image_fingerprint_changed")
        with source.open("rb") as handle:
            content = handle.read(store.MAX_BYTES + 1)
        if len(content) > store.MAX_BYTES or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("local_image_fingerprint_changed")
        with Image.open(BytesIO(content)) as image:
            image.load()
        mime = store.image_info(source)[1]
    except (OSError, ValueError, KeyError, TypeError):
        row.update(status="blocked", error="local_image_unavailable_or_changed", updated_at=time.time(), next_attempt_at=None)
        with _lock(ROOT / "locks" / digest[:2] / f"{digest}.lock", wait=True) as locked:
            if locked:
                _archive(path, row, "blocked")
        logger.warning("event=listing.artwork_mirror.original_changed")
        return "blocked"
    try:
        from listing.services.artwork_upload import _upload_to_superbed
        from listing.services.image_cos import is_cos_url
        mirrored = _bed_url(_upload_to_superbed(source.name, content, mime,
                                              timeout=NETWORK_TIMEOUT, attempts=1))
        if not is_cos_url(mirrored):
            mirrored = None
    except Exception as exc:
        logger.warning("event=listing.artwork_mirror.upload_failed error_type=%s", type(exc).__name__)
        mirrored = None
    now = time.time()
    if mirrored:
        row.update(status="completed", mirror_url=mirrored, error=None, completed_at=now,
                   updated_at=now, next_attempt_at=None)
    else:
        delay = min(60, 5 * 2 ** min(max(row["attempts"] - 1, 0), 4))
        row.update(status="retry_wait", error="cos_unavailable", updated_at=now,
                   next_attempt_at=now + delay * 60)
    with _lock(ROOT / "locks" / digest[:2] / f"{digest}.lock", wait=True) as locked:
        if locked:
            if mirrored:
                _archive(path, row, "completed")
            else:
                _write(path, row)
    return row["status"]


def _health_snapshot():
    """Count live file-backed work, not successful historical receipts or DB rows."""
    pending = blocked = invalid = 0
    oldest = time.time()
    for path in (ROOT / "pending").glob("*/*.json"):
        try:
            row = _load(path, path.stem)
            if row["status"] == "completed":
                continue
            if row["status"] == "blocked":
                blocked += 1
                continue
            created = float(row["created_at"])
            if not math.isfinite(created) or created < 0:
                raise ValueError("invalid_created_at")
            pending += 1
            oldest = min(oldest, created)
        except (OSError, ValueError, KeyError, TypeError):
            invalid += 1
    for path in (ROOT / "blocked").glob("*/*.json"):
        
        
        if not (_path("pending", path.stem).exists() or _path("completed", path.stem).exists()):
            blocked += 1
    return {"pending_count": pending, "oldest_pending_age": max(0, time.time() - oldest),
            "blocked_count": blocked, "invalid_count": invalid}


def run_job():
    if not _enabled():
        return {"skipped": "disabled_or_role"}
    counts = {"completed": 0, "retry_wait": 0, "blocked": 0, "invalid": 0, "skipped": 0, "locked": 0}
    try:
        with _lock(ROOT / "worker.lock") as locked:
            if not locked:
                return {"skipped": "locked"}
            failures = 0
            try:
                runtime = json.loads((ROOT / "runtime.json").read_text(encoding="utf-8"))
                failures = runtime["consecutive_failures"]
                if type(failures) is not int or failures < 0:
                    raise ValueError("invalid_failure_count")
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError):
                counts["invalid"] += 1
                failures = 0
            due = []
            for path in (ROOT / "pending").glob("*/*.json"):
                try:
                    if not re.fullmatch(r"[0-9a-f]{64}", path.stem):
                        raise ValueError("invalid_mirror_name")
                    row = _load(path, path.stem)
                    if row.get("status") == "completed" or float(row.get("next_attempt_at") or 0) <= time.time():
                        due.append((float(row.get("next_attempt_at") or 0), float(row.get("created_at") or 0), path, row))
                        if len(due) > BATCH_LIMIT:
                            due = heapq.nsmallest(BATCH_LIMIT, due)
                except (ValueError, OSError, TypeError):
                    counts["invalid"] += 1
                    logger.warning("event=listing.artwork_mirror.invalid_record")
            for _, _, path, row in sorted(due)[:BATCH_LIMIT]:
                try:
                    had_completed_receipt = row.get("status") == "completed"
                    status = _process(path, row)
                    counts[status] += 1
                    if status == "completed" and not had_completed_receipt:
                        failures = 0
                    elif status == "retry_wait":
                        failures += 1
                except (OSError, ValueError, TypeError):
                    counts["invalid"] += 1
                    logger.warning("event=listing.artwork_mirror.process_failed")
            _write(ROOT / "runtime.json", {"consecutive_failures": failures})
            from listing.services.artwork_mirror_alerts import check_health
            snapshot = _health_snapshot()
            snapshot["invalid_count"] = max(snapshot["invalid_count"], counts["invalid"])
            counts["queue"] = snapshot
            try:
                counts["health"] = check_health(ROOT, consecutive_failures=failures, **snapshot)
            except Exception:
                
                logger.warning("event=listing.artwork_mirror.health_check_failed")
    except (OSError, ImportError):
        logger.warning("event=listing.artwork_mirror.queue_unavailable")
        try:
            from listing.services.artwork_mirror_alerts import check_health
            check_health(ROOT, pending_count=0, oldest_pending_age=0, blocked_count=0,
                         consecutive_failures=0, queue_unavailable=True)
        except Exception:
            logger.warning("event=listing.artwork_mirror.health_check_failed")
        return {"skipped": "queue_unavailable"}
    return counts


def register_scheduled_job(*, startup=True, quiet=False):
    if not _enabled():
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR),
                             run_job, startup=startup, quiet=quiet)
