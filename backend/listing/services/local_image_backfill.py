"""Manually recover Listing images on the Linux website data disk.

Default: read-only inventory, no downloads/index writes. --apply is bounded;
unfingerprinted copies are display-only. Hash mismatches stay private for review.
Neither the business database nor Superbed/COS is written by this tool.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
import hashlib
import http.client
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import sqlite3
import stat
import sys
import time
from urllib.parse import urljoin, urlsplit

from PIL import Image
from sqlalchemy import bindparam, text

import local_image_store as store
from listing.constants import LISTING_PRODUCT_IMAGES_TABLE
from listing.services.image_local_backup import is_bed_host


from listing.services.image_cos import _PinnedHTTPSConnection, _public_host

MAX_BYTES = 20 * 1024 * 1024
MIN_FREE = 10 * 1024 ** 3
_BED_ONLY_URL_PATTERN = (r"^https?://([a-z0-9-]+[.])*(superbed[.]cc|imgdb[.]cc|imgdb[.]cn|"
                         r"imgdd[.]cc|imgos[.]cn)(:[0-9]+)?/")


class UnsupportedImageFormat(ValueError):
    def __init__(self, image_format):
        self.image_format = image_format
        super().__init__("unsupported_image_format")


def _backup_url_path(url):
    try:
        parsed = urlsplit(str(url))
        if (parsed.scheme in {"http", "https"} and is_bed_host(parsed.hostname)
                and not (parsed.username or parsed.password or parsed.fragment)
                and re.fullmatch(r"/i/[A-Za-z0-9][A-Za-z0-9._-]*", parsed.path)):
            return parsed.path
    except ValueError:
        pass
    return None


class BackupIndex:
    """Read metadata once per run; never add indexes or modify the backup."""
    def __init__(self, root, *, fingerprint_index=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("backup_root_not_directory")
        self.exact, self.paths = {}, {}
        database = self.root / "manifest.sqlite"
        if database.is_file():
            if database.is_symlink():
                raise ValueError("backup_manifest_symlink")
            
            
            wal = database.with_name(database.name + "-wal")
            if wal.is_file() and wal.stat().st_size:
                raise ValueError("backup_manifest_has_wal")
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute("SELECT url,url_path,local_path,file_size,sha256,got_bytes,status FROM files WHERE status='done'")
                self._add(rows)
        else:
            mapping = self.root / "url-map.csv"
            if not mapping.is_file() or mapping.is_symlink():
                raise ValueError("backup_manifest_missing")
            with mapping.open(encoding="utf-8-sig", newline="") as handle:
                self._add(csv.DictReader(handle))
        self.md5s = {}
        if fingerprint_index is not None:
            from listing.services.backup_fingerprints import verified_rows
            
            
            hints = {}
            for hint in verified_rows(fingerprint_index, self.root):
                md5 = str(hint.get("md5") or "").lower()
                if not re.fullmatch(r"[a-f0-9]{32}", md5):
                    raise ValueError("fingerprint_index_metadata_invalid")
                key = (hint.get("local_path"), hint.get("sha256"), hint.get("file_size"))
                hints.setdefault(key, set()).add(md5)
            for rows in self.exact.values():
                for row in rows:
                    try:
                        key = (row.get("local_path"), str(row.get("sha256") or "").lower(), int(row.get("file_size")))
                    except (TypeError, ValueError):
                        continue
                    for md5 in hints.get(key, ()):
                        self.md5s.setdefault(md5, []).append(row)

    def _add(self, rows):
        for value in rows:
            row = dict(value)
            path = _backup_url_path(row.get("url"))
            if row.get("status") == "done" and path:
                self.exact.setdefault(row["url"], []).append(row)
                self.paths.setdefault(path, []).append(row)

    def lookup(self, url, *, expected_md5=None):
        path = _backup_url_path(url)
        exact = self.exact.get(url)
        rows = exact or self.paths.get(path, [])
        candidate = self._candidate(rows, "exact_url" if exact else "family_path")
        if candidate is not None:
            return candidate
        
        
        parsed = urlsplit(url)
        if (expected_md5 and re.fullmatch(r"[a-f0-9]{32}", expected_md5)
                and parsed.scheme in {"http", "https"} and is_bed_host(parsed.hostname)
                and not (parsed.username or parsed.password or parsed.fragment)):
            return self._candidate(self.md5s.get(expected_md5, []), "original_md5")
        return None

    def _candidate(self, rows, match):
        candidates, fingerprints = [], set()
        for row in rows:
            path = _backup_url_path(row.get("url"))
            digest = str(row.get("sha256") or "").lower()
            try:
                size, got = int(row["file_size"]), int(row["got_bytes"])
            except (KeyError, TypeError, ValueError):
                raise ValueError("backup_metadata_invalid") from None
            if (not re.fullmatch(r"[a-f0-9]{64}", digest) or not 0 < size <= MAX_BYTES or got != size
                    or row.get("url_path") != path):
                raise ValueError("backup_metadata_invalid")
            relative = str(row.get("local_path") or "")
            parts = PurePosixPath(relative)
            if ("\\" in relative or PureWindowsPath(relative).drive
                    or parts.is_absolute() or ".." in parts.parts
                    or parts != PurePosixPath("files" + path)):
                raise ValueError("backup_path_invalid")
            candidate = self.root / parts
            if any((self.root / PurePosixPath(*parts.parts[:n])).is_symlink()
                   for n in range(1, len(parts.parts) + 1)):
                raise ValueError("backup_path_invalid")
            fingerprints.add((digest, size))
            if candidate.is_file():
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(self.root / "files/i"):
                    raise ValueError("backup_path_invalid")
                candidates.append({"path": resolved, "sha256": digest, "size": size,
                                   "match": match})
        if len(fingerprints) > 1:
            raise ValueError("backup_hash_conflict")
        return candidates[0] if candidates else None


def _read_limited(handle, limit, limiter=None):
    content = bytearray()
    while chunk := handle.read(min(64 * 1024, limit + 1 - len(content))):
        content.extend(chunk)
        if limiter is not None:
            limiter.account(len(chunk))
        if len(content) > limit:
            raise ValueError("backup_size_mismatch")
    return bytes(content)


def _read_backup(candidate, *, limiter=None):
    descriptor = os.open(candidate["path"], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != candidate["size"]:
            raise ValueError("backup_size_mismatch")
        content = _read_limited(handle, MAX_BYTES, limiter)
    if len(content) != candidate["size"] or hashlib.sha256(content).hexdigest() != candidate["sha256"]:
        raise ValueError("backup_hash_mismatch")
    _validate(content)
    return content


def candidates(engine, *, after_id=0, limit=100, bed_only=False, through_id=None):
    """Keyset scan plus one bounded related-reference lookup; SELECT only."""
    source_filter = " AND LOWER(image_url) REGEXP :bed_pattern" if bed_only else ""
    params = {"after": after_id, "limit": limit}
    upper_filter = " AND id <= :through" if through_id is not None else ""
    if through_id is not None:
        params["through"] = through_id
    if bed_only:
        params["bed_pattern"] = _BED_ONLY_URL_PATTERN
    with engine.connect() as conn:
        page = [dict(row) for row in conn.execute(text(
            f"SELECT /*+ MAX_EXECUTION_TIME(3000) */ id, sku, image_type, image_url, source_url, image_md5 "
            f"FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE id > :after{upper_filter}{source_filter} ORDER BY id LIMIT :limit"
        ), params).mappings()]
        urls = list(dict.fromkeys(str(row.get("image_url") or "") for row in page))
        hashes = [hashlib.md5(url.encode()).hexdigest() for url in urls]
        related = []
        if hashes:
            query = text(f"SELECT /*+ MAX_EXECUTION_TIME(3000) */ id, sku, image_type, image_url, source_url, image_md5 "
                         f"FROM {LISTING_PRODUCT_IMAGES_TABLE} WHERE image_url_hash IN :hashes")
            related = [dict(row) for row in conn.execute(query.bindparams(bindparam("hashes", expanding=True)),
                                                       {"hashes": hashes}).mappings()]
    return page, related


def _download(url, max_bytes):
    for _ in range(4):
        parsed = urlsplit(url)
        if not is_bed_host(parsed.hostname):
            raise ValueError("redirect_or_source_not_allowed")
        try:
            address = _public_host(url)
        except RuntimeError:
            raise ValueError("source_address_not_public") from None
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        connection = (_PinnedHTTPSConnection(parsed.hostname, port, address) if parsed.scheme == "https"
                      else http.client.HTTPConnection(address, port, timeout=15))
        try:
            connection.request("GET", (parsed.path or "/") + ("?" + parsed.query if parsed.query else ""),
                               headers={"Host": parsed.netloc, "Accept-Encoding": "identity", "User-Agent": "Portal-Local-Image-Recovery"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                url = urljoin(url, response.getheader("Location") or "")
                continue
            if response.status != 200:
                raise ValueError(f"source_http_{response.status}")
            if int(response.getheader("Content-Length") or 0) > max_bytes:
                raise ValueError("download_budget_exceeded")
            content = bytearray()
            while chunk := response.read(min(64 * 1024, max_bytes + 1 - len(content))):
                content.extend(chunk)
                if len(content) > max_bytes:
                    raise ValueError("download_budget_exceeded")
            return bytes(content)
        finally:
            connection.close()
    raise ValueError("too_many_redirects")


def _validate(content):
    try:
        ext, _, _, _ = store._image_info(BytesIO(content))
    except ValueError as invalid:
        
        
        try:
            with Image.open(BytesIO(content)) as image:
                image_format = image.format
                if image_format in store.FORMATS or image.width * image.height > store.MAX_PIXELS:
                    raise invalid
                image.verify()
            with Image.open(BytesIO(content)) as image:
                for frame in range(getattr(image, "n_frames", 1)):
                    image.seek(frame)
                    if image.width * image.height > store.MAX_PIXELS:
                        raise invalid
                    image.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise invalid from None
        raise UnsupportedImageFormat(image_format) from None
    with Image.open(BytesIO(content)) as image:
        image.load()  
    return ext


def check_data_disk(data_root):
    root = Path(data_root).resolve(strict=True)
    if sys.platform != "linux" or not os.path.ismount(root) or not (root / ".mounted").is_file():
        raise ValueError("必须在Linux网站已挂载的数据盘执行，且具有.mounted哨兵")
    if (not store.IMAGE_ROOT.resolve().is_relative_to(root / "static")
            or not store.INDEX_ROOT.resolve().is_relative_to(root / "artwork_uploads")):
        raise ValueError("图片目录未接到指定持久数据盘，拒绝写入版本目录或本机临时盘")
    return root


def recover(page, related, *, apply=False, data_root=None, max_total_bytes=100 * 1024 * 1024,
            pause=1.0, emit=lambda record: None, backup_root=None, backup_fingerprint_index=None,
            backup_only=False, read_limiter=None, stop_requested=lambda: False):
    root = check_data_disk(data_root) if apply else None
    backup = (backup_root if isinstance(backup_root, BackupIndex)
              else BackupIndex(backup_root, fingerprint_index=backup_fingerprint_index) if backup_root is not None else None)
    if backup_fingerprint_index is not None and backup is None:
        raise ValueError("fingerprint_index_requires_backup_root")
    refs = {}
    for row in [*page, *related]:
        refs.setdefault(str(row.get("image_url") or ""), {})[row["id"]] = row
    stats = Counter(rows=len(page), downloaded_bytes=0, budget_used_bytes=0)
    failures = 0
    for url in dict.fromkeys(str(row.get("image_url") or "") for row in page):
        if stop_requested():
            stats["stopped_early"] = 1
            stats["stop_requested"] = 1
            break
        rows = list(refs[url].values())
        record = {"url": url, "references": [{"id": r["id"], "sku": r.get("sku"), "image_type": r.get("image_type")} for r in rows]}
        expected = {str(r.get("image_md5") or "").lower() for r in rows
                    if re.fullmatch(r"[a-fA-F0-9]{32}", str(r.get("image_md5") or ""))}
        record["expected_original_md5"] = sorted(expected)
        try:
            if not url or not is_bed_host(urlsplit(url).hostname):
                record["status"] = "unsupported_source"
            elif len(expected) > 1:
                record["status"] = "conflicting_original_hashes"
            else:
                backed_up = backup.lookup(url, expected_md5=next(iter(expected), None)) if backup is not None else None
                if backup is not None:
                    record["backup"] = ({"status": "available", "match": backed_up["match"],
                                         "size": backed_up["size"], "sha256": backed_up["sha256"]}
                                        if backed_up else {"status": "not_found"})
            if record.get("status"):
                pass
            elif not apply:
                record.update(status="inventory_only", original_hash_known=bool(expected),
                              registered_copy=store.find_source(url) is not None,
                              archive_candidate=any(store.trusted_path(r.get("source_url")) for r in rows)
                              if sys.platform == "linux" else "requires_linux_server_check")
            else:
                if shutil.disk_usage(root).free < MIN_FREE + MAX_BYTES:
                    raise ValueError("disk_free_space_below_10gib")
                registered = store.find_source(url, verify=True)
                registered_original = store.find_source(url, verify=True, original_only=True)
                paths = [registered, *(store.trusted_path(row.get("source_url")) for row in rows)]
                raw = None
                original = None
                for path in dict.fromkeys(paths):
                    if path and path.stat().st_size <= MAX_BYTES and (expected or path == registered_original):
                        with path.open("rb") as handle:
                            buf = _read_limited(handle, MAX_BYTES, read_limiter)
                        if hashlib.md5(buf).hexdigest() in expected or (not expected and path == registered_original):
                            _validate(buf)
                            raw, original = buf, path
                            break
                if raw is not None:
                    saved = store.save_public_image(raw, max_bytes=MAX_BYTES)
                    if not store.remember_source(url, saved["path"], md5=hashlib.md5(raw).hexdigest()):
                        raise OSError("index_write_failed")
                    record.update(status="verified_local_original", source="local_archive", bytes=len(raw),
                                  sha256=hashlib.sha256(raw).hexdigest())
                elif registered and not expected:
                    with registered.open("rb") as handle:
                        raw = _read_limited(handle, MAX_BYTES, read_limiter)
                    saved = store.save_public_image(raw, max_bytes=MAX_BYTES)
                    if not store.remember_source(url, saved["path"], md5=hashlib.md5(raw).hexdigest(), kind="remote_snapshot"):
                        raise OSError("index_write_failed")
                    record.update(status="cached_display_snapshot", source="local_snapshot", bytes=len(raw),
                                  sha256=hashlib.sha256(raw).hexdigest())
                elif not backed_up and backup_only:
                    record["status"] = "backup_missing"
                else:
                    if backed_up:
                        raw = _read_backup(backed_up, limiter=read_limiter)
                        record["source"] = "superbed_backup"
                        stats["backup_verified"] += 1
                        stats["backup_bytes"] += len(raw)
                    else:
                        remaining = max_total_bytes - stats["budget_used_bytes"]
                        if remaining <= 0:
                            raise ValueError("batch_download_budget_exhausted")
                        time.sleep(pause)
                        allowance = min(MAX_BYTES, remaining)
                        try:
                            raw = _download(url, allowance)
                        except Exception:
                            
                            
                            stats["budget_used_bytes"] += allowance
                            record["failed_attempt_budget"] = allowance
                            raise
                        stats["downloaded_bytes"] += len(raw)
                        stats["budget_used_bytes"] += len(raw)
                        record["source"] = "remote"
                    ext = _validate(raw)
                    md5 = hashlib.md5(raw).hexdigest()
                    sha = hashlib.sha256(raw).hexdigest()
                    record.update(downloaded_md5=md5, sha256=sha, bytes=len(raw), fetched_at=int(time.time()))
                    if md5 in expected or not expected:
                        saved = store.save_public_image(raw, max_bytes=MAX_BYTES)
                        kind = "original" if expected else "remote_snapshot"
                        if not store.remember_source(url, saved["path"], md5=md5, kind=kind):
                            raise OSError("index_write_failed")
                        record["status"] = "recovered_original" if expected else "cached_display_snapshot"
                    else:
                        
                        
                        target = store.INDEX_ROOT / "historical-review" / sha[:2] / f"{sha}.{ext}"
                        store._write_atomic(target, raw)
                        record.update(status="remote_snapshot_needs_review", reason="hash_differs",
                                      snapshot_path=str(target.resolve()))
                failures = 0
        except UnsupportedImageFormat as exc:
            record.update(status="unsupported_image_format", image_format=exc.image_format,
                          error="unsupported_image_format")
            failures = 0
        except Exception as exc:
            
            code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[a-z0-9_]+", str(exc)) else type(exc).__name__
            record.update(status="failed", error=code)
            failures += 1
        stats[record["status"]] += 1
        emit(record)
        if failures >= 5 or record.get("error") in {"disk_free_space_below_10gib", "batch_download_budget_exhausted", "download_budget_exceeded"}:
            stats["stopped_early"] = 1
            break
    return dict(stats)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--data-root", default="/srv/portal-data")
    parser.add_argument("--backup-root", help="只读Superbed备份根目录，含manifest.sqlite或url-map.csv")
    parser.add_argument("--backup-fingerprint-index", help="可选私有MD5派生索引；只在原MD5唯一且URL路径未命中时使用")
    parser.add_argument("--bed-only", action="store_true", help="首批仅按id扫描已知Superbed家族HTTP来源")
    parser.add_argument("--backup-only", action="store_true", help="仅使用已核验本地/NAS备份；缺失逐条记录，不访问HTTP")
    args = parser.parse_args(argv)
    if args.after_id < 0 or not 1 <= args.limit <= 500:
        parser.error("after-id必须非负；limit范围为1至500")
    if args.backup_fingerprint_index and not args.backup_root:
        parser.error("backup-fingerprint-index必须同时指定backup-root")
    if args.apply:
        check_data_disk(args.data_root)  
    from listing.db import get_db_engine
    page, related = candidates(get_db_engine(), after_id=args.after_id, limit=args.limit, bed_only=args.bed_only)
    stats = recover(page, related, apply=args.apply, data_root=args.data_root, backup_root=args.backup_root,
                    backup_fingerprint_index=args.backup_fingerprint_index,
                    backup_only=args.backup_only,
                    emit=lambda record: print(json.dumps(record, ensure_ascii=False), flush=True))
    print(json.dumps({"summary": stats, "scanned_through_id": max((row["id"] for row in page), default=args.after_id),
                      "next_after_id": None if stats.get("stopped_early") else max((row["id"] for row in page), default=args.after_id)},
                     ensure_ascii=False), flush=True)
    return 2 if stats.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
