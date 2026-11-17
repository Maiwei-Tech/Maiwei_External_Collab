"""Manually derive private MD5 lookup data from an unchanged Superbed backup.

No application configuration, business database, network or workers are imported.
The derived SQLite file is a disposable accelerator, never authoritative metadata.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sqlite3
import stat
import sys
import time


MAX_BYTES = 20 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024


class _RateLimit:
    def __init__(self, mib):
        self.rate = mib * 1024 * 1024
        self.started = time.monotonic()
        self.bytes = 0

    def account(self, size):
        self.bytes += size
        delay = self.bytes / self.rate - (time.monotonic() - self.started)
        if delay > 0:
            time.sleep(delay)


def _signature(path):
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("manifest_not_regular")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _manifest(root):
    path = root / "manifest.sqlite"
    signature = _signature(path)
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("backup_manifest_has_wal")
    return path, signature


def _manifest_digest(path, limiter):
    digest = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
            limiter.account(len(chunk))
    return digest.hexdigest()


def _metadata(row):
    relative = str(row["local_path"] or "")
    parts = PurePosixPath(relative)
    path = str(row["url_path"] or "")
    digest = str(row["sha256"] or "").lower()
    try:
        size, got = int(row["file_size"]), int(row["got_bytes"])
    except (TypeError, ValueError):
        raise ValueError("backup_metadata_invalid") from None
    if (not re.fullmatch(r"/i/[A-Za-z0-9][A-Za-z0-9._-]*", path)
            or "\\" in relative or PureWindowsPath(relative).drive
            or parts.is_absolute() or ".." in parts.parts
            or relative != "files" + path):
        raise ValueError("backup_path_invalid")
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not 0 < size <= MAX_BYTES or size != got:
        raise ValueError("backup_metadata_invalid")
    return relative, size, digest


@contextmanager
def _image_handle(root, relative):
    
    
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = PurePosixPath(relative).parts
        for part in parts[:-1]:
            next_directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = next_directory
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(descriptor, "rb") as handle:
            yield handle
    finally:
        os.close(directory)


def _fingerprint(root, row, limiter):
    relative, size, expected_sha = _metadata(row)
    md5, sha = hashlib.md5(), hashlib.sha256()
    count = 0
    with _image_handle(root, relative) as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size != size:
            raise ValueError("backup_size_mismatch")
        while chunk := handle.read(min(CHUNK_BYTES, size + 1 - count)):
            count += len(chunk)
            limiter.account(len(chunk))
            md5.update(chunk)
            sha.update(chunk)
            if count > size:
                raise ValueError("backup_size_mismatch")
        after = os.fstat(handle.fileno())
    if count != size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("backup_size_mismatch")
    if sha.hexdigest() != expected_sha:
        raise ValueError("backup_hash_mismatch")
    return relative, size, expected_sha, md5.hexdigest()


@contextmanager
def _locked_index(path, *, write=False):
    import fcntl  
    path = Path(path).absolute()
    if write:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError("fingerprint_index_path_invalid")
    flags = os.O_RDWR | os.O_CREAT if write else os.O_RDONLY
    descriptor = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("fingerprint_index_path_invalid")
        if write:
            os.fchmod(descriptor, 0o600)
        elif info.st_mode & 0o077:
            raise ValueError("fingerprint_index_not_private")
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("fingerprint_index_busy") from None
        yield path
    finally:
        os.close(descriptor)


def verified_rows(index, backup_root):
    """Read only committed derived data; callers must rejoin the real manifest."""
    with _locked_index(index) as path:
        
        
        if any(sidecar.is_file() and sidecar.stat().st_size
               for sidecar in (path.with_name(path.name + "-journal"), path.with_name(path.name + "-wal"))):
            raise ValueError("fingerprint_index_needs_recovery")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            meta = dict(connection.execute("SELECT key,value FROM metadata"))
            if (meta.get("schema_version") != "1" or meta.get("backup_root") != str(backup_root)
                    or not re.fullmatch(r"[a-f0-9]{64}", meta.get("manifest_sha256", ""))):
                raise ValueError("fingerprint_index_metadata_invalid")
            return [dict(row) for row in connection.execute(
                "SELECT local_path,file_size,sha256,md5 FROM fingerprints WHERE status='verified'")]


def _previous_hints(previous_index, root, target, limiter):
    previous = Path(previous_index).absolute()
    if previous.resolve() == target.resolve() or (target.exists() and os.path.samefile(previous, target)):
        raise ValueError("previous_index_must_differ_from_target")
    hints = {}
    with _locked_index(previous) as previous:
        rows = verified_rows(previous, root)
        signature = _signature(previous)
        digest = _manifest_digest(previous, limiter)
        for row in rows:
            relative = str(row.get("local_path") or "")
            md5 = str(row.get("md5") or "").lower()
            try:
                relative, size, sha = _metadata({**row, "url_path": relative.removeprefix("files"),
                                                "got_bytes": row.get("file_size")})
            except ValueError:
                raise ValueError("previous_index_metadata_invalid") from None
            if not re.fullmatch(r"[a-f0-9]{32}", md5):
                raise ValueError("previous_index_metadata_invalid")
            proof = (size, sha, md5)
            if relative in hints and hints[relative] != proof:
                raise ValueError("previous_index_metadata_conflict")
            hints[relative] = proof
        if _signature(previous) != signature:
            raise ValueError("previous_index_changed")
    return hints, digest


def scan(backup_root, index, *, rate_mib=32, checkpoint=100, limit=None, emit=lambda record: None,
         previous_index=None):
    if sys.platform != "linux":
        raise ValueError("linux_required")
    if not 0 < rate_mib <= 32 or not 1 <= checkpoint <= 1000 or (limit is not None and limit < 1):
        raise ValueError("scan_limits_invalid")
    root = Path(backup_root).resolve(strict=True)
    target = Path(index).absolute()
    if target.resolve().is_relative_to(root):
        raise ValueError("fingerprint_index_inside_backup")
    manifest, signature = _manifest(root)
    limiter = _RateLimit(rate_mib)
    digest = _manifest_digest(manifest, limiter)
    if _signature(manifest) != signature:
        raise ValueError("backup_manifest_changed")
    previous, previous_digest = _previous_hints(previous_index, root, target, limiter) if previous_index is not None else ({}, "")
    if _signature(manifest) != signature:
        raise ValueError("backup_manifest_changed")
    stats = Counter(processed=0, verified=0, corrupt=0, reused_verified=0, newly_hashed=0)
    errors = Counter()
    with _locked_index(target, write=True) as target:
        with closing(sqlite3.connect(target)) as output, closing(sqlite3.connect(
                manifest.as_uri() + "?mode=ro&immutable=1", uri=True)) as source:
            output.execute("PRAGMA journal_mode=DELETE")
            output.execute("PRAGMA synchronous=FULL")
            output.execute("CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            output.execute("CREATE TABLE IF NOT EXISTS fingerprints(manifest_rowid INTEGER PRIMARY KEY,"
                           "local_path TEXT, file_size INTEGER, sha256 TEXT, md5 TEXT, status TEXT NOT NULL,error TEXT)")
            output.execute("CREATE INDEX IF NOT EXISTS fingerprints_md5 ON fingerprints(md5) WHERE status='verified'")
            meta = dict(output.execute("SELECT key,value FROM metadata"))
            identity = {"schema_version": "1", "backup_root": str(root), "manifest_sha256": digest}
            if previous_digest:
                identity["previous_index_sha256"] = previous_digest
            if meta and (any(meta.get(key) != value for key, value in identity.items())
                         or meta.get("previous_index_sha256", "") != previous_digest):
                raise ValueError("fingerprint_manifest_changed_use_new_index")
            if not meta:
                output.executemany("INSERT INTO metadata VALUES(?,?)", [*identity.items(), ("cursor", "0")])
                output.commit()
            cursor = int(meta.get("cursor", "0"))
            source.row_factory = sqlite3.Row
            complete = False
            while limit is None or stats["processed"] < limit:
                count = min(checkpoint, limit - stats["processed"]) if limit is not None else checkpoint
                batch = source.execute("SELECT rowid AS manifest_rowid,url_path,local_path,file_size,sha256,got_bytes "
                                       "FROM files WHERE rowid>? AND status='done' ORDER BY rowid LIMIT ?",
                                       (cursor, count)).fetchall()
                if not batch:
                    complete = True
                    break
                for row in batch:
                    result = {"manifest_rowid": row["manifest_rowid"], "local_path": None,
                              "file_size": None, "sha256": None, "md5": None, "status": "corrupt", "error": None}
                    try:
                        relative, size, sha = _metadata(row)
                        proof = previous.get(relative)
                        if proof is not None and proof[:2] == (size, sha):
                            
                            
                            with _image_handle(root, relative) as handle:
                                info = os.fstat(handle.fileno())
                                if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                                    raise ValueError("backup_size_mismatch")
                            md5 = proof[2]
                            stats["reused_verified"] += 1
                        else:
                            relative, size, sha, md5 = _fingerprint(root, row, limiter)
                            stats["newly_hashed"] += 1
                        result.update(local_path=relative, file_size=size, sha256=sha, md5=md5, status="verified")
                    except (OSError, ValueError) as exc:
                        code = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                        result["error"] = code
                        errors[code] += 1
                    output.execute("INSERT OR REPLACE INTO fingerprints VALUES(:manifest_rowid,:local_path,"
                                   ":file_size,:sha256,:md5,:status,:error)", result)
                    cursor = row["manifest_rowid"]
                    stats["processed"] += 1
                    stats[result["status"]] += 1
                if _signature(manifest) != signature:
                    raise ValueError("backup_manifest_changed")
                output.execute("INSERT OR REPLACE INTO metadata VALUES('cursor',?)", (str(cursor),))
                output.commit()
                emit({**stats, "errors": dict(errors), "bytes_read": limiter.bytes,
                      "scanned_through_rowid": cursor, "complete": False})
                if len(batch) < count:
                    complete = True
                    break
            summary = {**stats, "errors": dict(errors), "bytes_read": limiter.bytes,
                       "scanned_through_rowid": cursor, "complete": complete,
                       "indexed_verified_total": output.execute("SELECT COUNT(*) FROM fingerprints WHERE status='verified'").fetchone()[0],
                       "indexed_corrupt_total": output.execute("SELECT COUNT(*) FROM fingerprints WHERE status='corrupt'").fetchone()[0]}
            emit(summary)
            return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-root", required=True)
    parser.add_argument("--index", required=True, help="私有派生SQLite，必须位于原备份目录之外")
    parser.add_argument("--previous-index", help="可选只读旧派生索引；仅复用与当前清单SHA/大小/相对路径完全一致的MD5证明")
    parser.add_argument("--rate-mib", type=float, default=32, help="NAS读取上限MiB/s，最大32")
    parser.add_argument("--checkpoint", type=int, default=100)
    parser.add_argument("--limit", type=int, help="本次最多扫描文件数；再次运行自动续扫")
    args = parser.parse_args(argv)
    try:
        summary = scan(args.backup_root, args.index, rate_mib=args.rate_mib, checkpoint=args.checkpoint,
                       limit=args.limit, previous_index=args.previous_index,
                       emit=lambda record: print(json.dumps(record), flush=True))
        return 2 if summary["indexed_corrupt_total"] else 0
    except KeyboardInterrupt:
        print(json.dumps({"status": "interrupted", "resume": "last_committed_checkpoint"}), flush=True)
        return 130
    except (OSError, ValueError, sqlite3.Error) as exc:
        code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[a-z0-9_]+", str(exc)) else type(exc).__name__
        print(json.dumps({"status": "failed", "error": code}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
