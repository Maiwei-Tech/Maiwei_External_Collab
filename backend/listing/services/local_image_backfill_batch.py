"""Manual, resumable NAS-only Listing recovery. Database access is SELECT only.

Run with the existing operations bootstrap, never import/start main or a worker.
Reports/checkpoints are private local files. --apply never accesses HTTP/COS.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import uuid

from sqlalchemy import text

import local_image_store as store
from listing.services import backup_fingerprints as fingerprints
from listing.services import local_image_backfill as recovery


def _private_path(value, backup_root):
    path = Path(value).absolute()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (path.is_symlink() or path.parent.resolve() != path.parent
            or path.is_relative_to(backup_root) or path.is_relative_to(store.IMAGE_ROOT.resolve())):
        raise ValueError("batch_output_path_invalid")
    return path


def _completed_fingerprints(index, root):
    
    
    with fingerprints._locked_index(index) as path:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            meta = dict(connection.execute("SELECT key,value FROM metadata"))
        manifest = root / "manifest.sqlite"
        with closing(sqlite3.connect(manifest.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            last = connection.execute("SELECT COALESCE(MAX(rowid),0) FROM files WHERE status='done'").fetchone()[0]
        if int(meta.get("cursor", "-1")) < last:
            raise ValueError("fingerprint_index_incomplete")


def _freeze_id(engine):
    with engine.connect() as connection:
        return int(connection.execute(text(
            f"SELECT /*+ MAX_EXECUTION_TIME(3000) */ COALESCE(MAX(id),0) FROM {recovery.LISTING_PRODUCT_IMAGES_TABLE}"
        )).scalar_one())


def run_batch(engine, *, backup_root, checkpoint_path, report_path, apply=False,
              backup_fingerprint_index=None, data_root="/srv/portal-data", after_id=0,
              through_id=None, page_size=100, max_pages=3000, rate_mib=32,
              stop_requested=lambda: False, emit=lambda summary: None):
    """One BackupIndex per run; only fully reported, nonfailed pages advance.

    Missing/conflicting images are retained in the report and do not stop a run.
    Failed/partial pages retain the previous cursor and are safe to retry.
    Inventory and apply use separate checkpoints, preventing inventory from
    accidentally skipping work during a subsequent apply run.
    """
    if sys.platform != "linux":
        raise ValueError("linux_required")
    if (after_id < 0 or through_id is not None and through_id < after_id
            or not 1 <= page_size <= 500 or not 1 <= max_pages <= 10000 or not 0 < rate_mib <= 32):
        raise ValueError("batch_limits_invalid")
    if apply:
        recovery.check_data_disk(data_root)
    root = backup_root.root if isinstance(backup_root, recovery.BackupIndex) else Path(backup_root).resolve(strict=True)
    index_path = str(Path(backup_fingerprint_index).resolve(strict=True)) if backup_fingerprint_index else None
    if index_path:
        _completed_fingerprints(index_path, root)
    backup = backup_root if isinstance(backup_root, recovery.BackupIndex) else recovery.BackupIndex(root, fingerprint_index=index_path)
    checkpoint = _private_path(checkpoint_path, root)
    report = _private_path(report_path, root)
    if report == checkpoint:
        raise ValueError("batch_output_path_invalid")
    identity = {"backup_root": str(root), "fingerprint_index": index_path, "apply": bool(apply),
                "data_root": str(Path(data_root).resolve()), "page_size": page_size, "report": str(report)}
    limiter = fingerprints._RateLimit(rate_mib)
    attempted, run_id = Counter(), uuid.uuid4().hex
    with fingerprints._locked_index(checkpoint.with_name(checkpoint.name + ".lock"), write=True):
        if checkpoint.exists():
            info = checkpoint.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
                raise ValueError("batch_checkpoint_not_private")
            state = json.loads(checkpoint.read_text(encoding="utf-8"))
            if (state.get("version") != 1 or state.get("identity") != identity
                    or after_id not in {0, state.get("after_id")}
                    or through_id is not None and through_id != state.get("through_id")):
                raise ValueError("batch_checkpoint_mismatch")
        else:
            frozen = _freeze_id(engine) if through_id is None else through_id
            if frozen < after_id:
                raise ValueError("batch_cursor_after_frozen_end")
            state = {"version": 1, "identity": identity, "after_id": after_id,
                     "through_id": frozen, "pages": 0, "totals": {}, "complete": False, "report_bytes": 0}
            store._write_atomic(checkpoint, json.dumps(state).encode())
        if (not isinstance(state.get("after_id"), int) or not isinstance(state.get("through_id"), int)
                or not 0 <= state["after_id"] <= state["through_id"]
                or not isinstance(state.get("report_bytes"), int) or state["report_bytes"] < 0):
            raise ValueError("batch_checkpoint_invalid")
        if state["report_bytes"] and (not report.exists() or report.stat().st_size < state["report_bytes"]):
            raise ValueError("batch_report_missing_committed_records")
        descriptor = os.open(report, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("batch_report_invalid")
            os.fchmod(handle.fileno(), 0o600)
            reason = "complete" if state["complete"] else "page_limit"
            try:
                for _ in range(max_pages):
                    if state["complete"]:
                        break
                    if stop_requested():
                        reason = "stop_requested"
                        break
                    page, related = recovery.candidates(engine, after_id=state["after_id"], limit=page_size,
                                                        bed_only=True, through_id=state["through_id"])
                    if not page:
                        state["complete"] = True
                        store._write_atomic(checkpoint, json.dumps(state).encode())
                        reason = "complete"
                        break
                    page_start = state["after_id"]
                    def record(value):
                        handle.write(json.dumps({"run_id": run_id, "page_after_id": page_start,
                                                 "through_id": state["through_id"], **value}, ensure_ascii=False) + "\n")
                    stats = recovery.recover(page, related, apply=apply, data_root=data_root,
                                             backup_root=backup, backup_only=True, read_limiter=limiter,
                                             stop_requested=stop_requested, emit=record)
                    handle.flush()
                    os.fsync(handle.fileno())
                    attempted.update(stats)
                    if stats.get("failed") or stats.get("stopped_early"):
                        reason = "failed_page" if stats.get("failed") else "stop_requested"
                        break
                    state["after_id"] = max(row["id"] for row in page)
                    state["pages"] += 1
                    totals = Counter(state["totals"])
                    totals.update(stats)
                    state["totals"] = dict(totals)
                    state["report_bytes"] = os.fstat(handle.fileno()).st_size
                    if len(page) < page_size or state["after_id"] == state["through_id"]:
                        state["complete"], reason = True, "complete"
                    store._write_atomic(checkpoint, json.dumps(state).encode())
                    emit({"after_id": state["after_id"], "through_id": state["through_id"],
                          "pages": state["pages"], "complete": state["complete"], "totals": state["totals"]})
            except KeyboardInterrupt:
                
                
                handle.flush()
                os.fsync(handle.fileno())
                reason = "interrupted"
            summary = {"reason": reason, "complete": state["complete"], "after_id": state["after_id"],
                       "through_id": state["through_id"], "pages": state["pages"], "totals": state["totals"],
                       "attempted": dict(attempted), "bytes_read": limiter.bytes, "run_id": run_id}
            emit(summary)
            return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-root", required=True)
    parser.add_argument("--backup-fingerprint-index")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--data-root", default="/srv/portal-data")
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--through-id", type=int)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=3000)
    parser.add_argument("--rate-mib", type=float, default=32)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-only", action="store_true", help="apply必须显式指定；永不尝试HTTP")
    args = parser.parse_args(argv)
    if args.apply and not args.backup_only:
        parser.error("apply必须同时指定backup-only；批处理不支持HTTP恢复")
    try:
        if args.apply:
            recovery.check_data_disk(args.data_root)
        
        
        from listing.db import get_db_engine
        summary = run_batch(get_db_engine(), backup_root=args.backup_root,
                            backup_fingerprint_index=args.backup_fingerprint_index,
                            checkpoint_path=args.checkpoint, report_path=args.report, apply=args.apply,
                            data_root=args.data_root, after_id=args.after_id, through_id=args.through_id,
                            page_size=args.page_size, max_pages=args.max_pages, rate_mib=args.rate_mib,
                            emit=lambda item: print(json.dumps(item), flush=True))
        return 0 if summary["complete"] else 130 if summary["reason"] in {"interrupted", "stop_requested"} else 2
    except (OSError, ValueError, sqlite3.Error) as exc:
        code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[a-z0-9_]+", str(exc)) else type(exc).__name__
        print(json.dumps({"status": "failed", "error": code}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
