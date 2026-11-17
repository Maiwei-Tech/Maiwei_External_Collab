"""Explicit, resumable NAS history import. No worker, task mutation or notification.

Run with --plan and --receipts to prepare a database backup; --apply enables the
reviewed uploads and append-only history writes. Source originals stay unchanged.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import threading

from PIL import Image
from sqlalchemy import bindparam, text
from sqlalchemy.exc import OperationalError

from listing.db import get_db_engine
from listing.services.artwork_history_import import archive_fingerprint, persist_archive


def append_record(path, record):
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        handle.flush()


def backup(engine, archives, path):
    skus = sorted({a["sku"] for a in archives})
    with engine.connect() as conn, path.open("x", encoding="utf-8") as handle:
        conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
        for table in ("listing_product_master", "listing_artwork_tasks", "listing_product_images", "listing_product_events"):
            query = text(f"SELECT * FROM {table} WHERE sku IN :skus").bindparams(bindparam("skus", expanding=True))
            for row in conn.execute(query, {"skus": skus}).mappings():
                handle.write(json.dumps({"table": table, "row": dict(row)}, ensure_ascii=False, default=str) + "\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_image(root, item):
    path = root.joinpath(item["relative"]).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
        raise ValueError("Unapproved source path")
    before = path.stat()
    data = path.read_bytes()
    after = path.stat()
    if (len(data) != item["bytes"] or before.st_mtime_ns != after.st_mtime_ns
            or datetime.fromtimestamp(before.st_mtime).isoformat() != item["mtime"]):
        raise ValueError("Source changed after inventory")
    with Image.open(BytesIO(data)) as im:
        mime = Image.MIME[im.format]
        width, height = im.size
        im.verify()
    sha = hashlib.sha256(data).hexdigest()
    return {"sha256": sha, "md5": hashlib.md5(data).hexdigest(), "fileName": path.name,
            "size": len(data), "mime": mime, "width": width, "height": height,
            "relative": item["relative"]}, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--receipts", required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    plan_path, directory = Path(args.plan).resolve(), Path(args.receipts).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if args.apply and plan.get("reviewStatus") != "mapping_crosschecked":
        raise ValueError("Plan is not cross-checked: verify SKU/variant mappings before applying")
    archives = [a for a in plan["archives"] if a["status"] == "ready"]
    plan_hash = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    receipt_path, state_path = directory / "uploads.jsonl", directory / "archives.jsonl"
    receipts = {}
    if receipt_path.exists():
        for line in receipt_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            receipts[row["sha256"]] = row
    completed = {}
    if state_path.exists():
        for line in state_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            completed[row["archiveId"]] = row
    archives = [a for a in archives if not (
        completed.get(a["archiveId"], {}).get("status") in ("existing", "imported")
        and completed[a["archiveId"]].get("fingerprint") == archive_fingerprint(a)
    ) and completed.get(a["archiveId"], {}).get("status") != "needs_review"]
    if args.limit:
        archives = archives[:args.limit]
    print(json.dumps({"pendingArchives": len(archives), "apply": args.apply}, ensure_ascii=False), flush=True)
    if not archives:
        return 0
    engine = get_db_engine()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_path = directory / f"backup-{stamp}.jsonl"
    try:
        backup_hash = backup(engine, archives, backup_path)
        
        engine.dispose()
        append_record(directory / "runs.jsonl", {"batchId": stamp, "planSha256": plan_hash,
            "backup": str(backup_path), "backupSha256": backup_hash, "apply": args.apply,
            "operator": args.operator, "archiveCount": len(archives)})
        print(json.dumps({"backup": str(backup_path), "sha256": backup_hash}), flush=True)
        if not args.apply:
            return 0
        from listing.services.artwork_upload import _upload_batch_to_superbed, _upload_to_superbed, _is_image_bed_url
        write_lock, hash_guard, persist_lock = threading.Lock(), threading.Lock(), threading.Lock()
        hash_locks = {}
        stopped = threading.Event()

        def process(archive):
            if stopped.is_set():
                return {"status": "not_started", "archiveId": archive["archiveId"]}
            try:
                sources = {}
                for item in archive["files"]:
                    meta, buf = source_image(root, item)
                    sources.setdefault(meta["sha256"], (meta, buf))
                
                with hash_guard:
                    locks = [hash_locks.setdefault(sha, threading.Lock()) for sha in sorted(sources)]
                with ExitStack() as stack:
                    for lock in locks:
                        stack.enter_context(lock)
                    images, pending = [], []
                    for sha, (meta, buf) in sources.items():
                        if sha in receipts:
                            images.append({**meta, "url": receipts[sha]["url"]})
                        else:
                            pending.append((meta, buf))
                    for start in range(0, len(pending), 8):
                        chunk = pending[start:start + 8]
                        items = [{"filename": m["sha256"] + Path(m["fileName"]).suffix,
                                  "mime_type": m["mime"], "buf": buf} for m, buf in chunk]
                        urls = _upload_batch_to_superbed(items, timeout=120)
                        
                        for index, url in urls.items():
                            if not _is_image_bed_url(url):
                                continue
                            meta = chunk[index][0]
                            receipt = {**meta, "url": url, "uploadedAt": datetime.now().isoformat()}
                            with write_lock:
                                append_record(receipt_path, receipt)
                                receipts[meta["sha256"]] = receipt
                            images.append(receipt)
                        for index, (meta, buf) in enumerate(chunk):
                            if meta["sha256"] in receipts:
                                continue
                            url = _upload_to_superbed(items[index]["filename"], buf, meta["mime"], timeout=120)
                            if not url or not _is_image_bed_url(url):
                                raise RuntimeError("Image hosting did not return a valid receipt")
                            receipt = {**meta, "url": url, "uploadedAt": datetime.now().isoformat()}
                            with write_lock:
                                append_record(receipt_path, receipt)
                                receipts[meta["sha256"]] = receipt
                            images.append(receipt)
                order = {item["relative"]: index for index, item in enumerate(archive["files"])}
                images.sort(key=lambda item: order[item["relative"]])
                
                with persist_lock:
                    for attempt in range(3):
                        try:
                            result = persist_archive(engine, archive, images, operator=args.operator, batch_id=stamp)
                            break
                        except OperationalError as exc:
                            
                            if not exc.orig.args or exc.orig.args[0] != 1213 or attempt == 2:
                                raise
                with write_lock:
                    append_record(state_path, {"archiveId": archive["archiveId"], "sku": archive["sku"],
                                              "images": len(images), "fingerprint": archive_fingerprint(archive), **result})
                return {"sku": archive["sku"], **result}
            except Exception as exc:
                with write_lock:
                    append_record(directory / "failures.jsonl", {"archiveId": archive["archiveId"], "error": str(exc), "at": datetime.now().isoformat()})
                return {"status": "failed", "sku": archive["sku"], "error": str(exc)}

        failures = total_failures = 0
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(process, archive) for archive in archives]
            for count, future in enumerate(as_completed(futures), 1):
                result = future.result()
                if result["status"] == "failed":
                    failures += 1
                    total_failures += 1
                elif result["status"] != "not_started":
                    failures = 0
                if failures >= 3:
                    stopped.set()
                if result["status"] != "not_started":
                    print(json.dumps({"done": count, "total": len(archives), **result}, ensure_ascii=False), flush=True)
        return 1 if total_failures else 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
