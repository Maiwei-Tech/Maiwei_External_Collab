"""Small, safe fields for offline baselines; no database or application imports."""
from __future__ import annotations

import contextvars
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import itertools
import json
import logging
import os
from pathlib import Path
import re
import uuid

_request = contextvars.ContextVar("baseline_request", default=None)
_VERSION_FILE = Path(__file__).resolve().parents[2] / "DEPLOYED_COMMIT"
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "CONNECT"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _read_version():
    try:
        version = _VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        version = "unknown"
    if not re.fullmatch(r"[a-fA-F0-9]{7,64}", version):
        version = "unknown"
    return version



_RELEASE_VERSION = _read_version()


@lru_cache(maxsize=4)
def _process(pid):
    
    version = _RELEASE_VERSION
    return ({"version": version, "worker": f"{pid}-{uuid.uuid4().hex[:12]}",
             "worker_observed_since": utc_now()}, itertools.count(1))


def route_template(scope) -> str:
    """Only framework-owned templates; never copy arbitrary incoming path segments."""
    route = scope.get("route")
    value = getattr(route, "path_format", None) or getattr(route, "path", None)
    return value if isinstance(value, str) and re.fullmatch(r"/[A-Za-z0-9_{}:/.-]{0,255}", value) else "/_unmatched"


def method_name(value) -> str:
    return value if value in _METHODS else "OTHER"


def begin_request(scope):
    return _request.set((scope, uuid.uuid4().hex))


def end_request(token):
    _request.reset(token)


def request_context():
    current = _request.get()
    if current is None:
        return None
    scope, request_id = current
    return {"method": method_name(scope.get("method")), "route": route_template(scope),
            "request_id": request_id}


def event(kind, **fields) -> str:
    identity, sequence = _process(os.getpid())
    seq = next(sequence)
    return json.dumps({"schema": 1, "kind": kind, "at": utc_now(), **identity,
                       "event_id": f"{identity['worker']}:{seq}", **fields},
                      ensure_ascii=True, separators=(",", ":"))


def sql_fingerprint(statement: str) -> str:
    
    text = re.sub(r"/\*.*?\*/|--[^\n]*", " ", statement or "", flags=re.S)
    text = re.sub(r"'(?:''|[^'])*'|\b\d+(?:\.\d+)?\b", "?", text)
    text = re.sub(r"%\([^)]+\)s|:[A-Za-z_]\w*|%s", "?", text)
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()[:20]


def job_work_kind(job_id, status, details):
    """No inference from duration or scheduler 'success'; counts are attempt evidence."""
    if status == "skipped" or (isinstance(details, dict) and details.get("skipped")):
        return "skipped"
    if not isinstance(details, dict):
        return "unknown"
    
    if job_id == "amz_business_orders_dispatch":
        values = [details.get(k) for k in ("processed", "failed")]
        if all(type(v) is int and v >= 0 for v in values):
            return "work_observed" if sum(values) else "empty_poll"
    
    if any(type(details.get(k)) is int and details[k] > 0
           for k in ("processed", "done", "completed", "inserted", "updated", "failed")):
        return "work_observed"
    return "unknown"


def log_job(phase, job_id, run_id, *, status=None, duration_ms=None, details=None):
    """Observation only; failure must not affect the existing scheduler transaction."""
    try:
        safe_job = job_id if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", job_id) else "unknown"
        fields = {"job": safe_job, "run_id": int(run_id)}
        if phase == "finished":
            fields.update(status=status if status in {"success", "failed", "partial", "skipped"} else "unknown",
                          duration_ms=duration_ms, work_kind=job_work_kind(job_id, status, details))
        logging.getLogger("portal.baseline").info("obs=%s", event(f"job_{phase}", **fields))
    except Exception:
        pass
