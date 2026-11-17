"""Bounded, SELECT-only inventory of historical warehouse photo references.

No image downloads, source-index writes, business updates, or worker startup.
Run each source separately with its returned id cursor. URLs remain business
references; this inventory does not authorize publishing private evidence.
"""
from __future__ import annotations

import argparse
import json
from urllib.parse import urlsplit

from sqlalchemy import text


SOURCES = {
    "packages": ("warehouse_packages", ("label_photo_url", "package_photo_url", "parent_relation_json")),
    "qc_units": ("warehouse_qc_units", ("sample_photos_json",)),
    "exceptions": ("warehouse_exceptions", ("photos_json",)),
    "return_receipts": ("warehouse_exception_resolutions", ("return_receipt_json",)),
    "legacy_nodes": ("purchase_warehouse_flow_nodes", ("attachments_json",)),
}


def _arguments(source, after_id, limit):
    if source not in SOURCES:
        raise ValueError("unknown warehouse image source")
    if type(after_id) is not int or after_id < 0 or type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("after_id must be nonnegative; limit must be between 1 and 500")


def extract_references(source, row):
    """Extract only documented URL fields and separate Lingxing file IDs.

    Every reference retains table/id/column/JSON pointer. Unknown JSON shapes
    produce explicit issues rather than recursively guessing which link is an
    image. No local or remote filesystem is accessed here.
    """
    _arguments(source, 0, 1)
    table, fields = SOURCES[source]
    if type(row.get("id")) is not int or row["id"] <= 0:
        raise ValueError("warehouse row id must be a positive integer")
    references, issues = [], []

    def location(field, path=""):
        return {"table": table, "id": row["id"], "field": field, "path": path}

    def issue(field, path, reason):
        issues.append({**location(field, path), "reason": reason})

    def url(value, field, path="", *, required=False):
        if value is None or value == "":
            if required:
                issue(field, path, "empty_photo_url")
            return
        if not isinstance(value, str):
            issue(field, path, "url_is_not_string")
            return
        value = value.strip()
        if not value:
            if required:
                issue(field, path, "empty_photo_url")
            return
        try:
            parsed = urlsplit(value)
            valid = (parsed.scheme in {"http", "https"} and bool(parsed.hostname)
                     and not (parsed.username or parsed.password))
            local = value.startswith("/static/product-images/") and not (parsed.query or parsed.fragment)
        except ValueError:
            valid = local = False
        if not (valid or local):
            issue(field, path, "unsupported_url")
            return
        references.append({**location(field, path), "ref_type": "url", "source_url": value,
                           "source_kind": "portal_local" if local else "external",
                           "access": "business_acl"})

    for field in fields:
        value = row.get(field)
        if value is None or value == "":
            continue
        if field in {"label_photo_url", "package_photo_url"}:
            url(value, field)
            continue
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                issue(field, "", "invalid_json")
                continue
        if value is None:
            continue
        if field == "parent_relation_json":
            if isinstance(value, dict):
                url(value.get("label_photo_url"), field, "/label_photo_url")
            else:
                issue(field, "", "expected_object")
            continue
        if not isinstance(value, list):
            issue(field, "", "expected_array")
            continue
        for index, entry in enumerate(value):
            path = f"/{index}"
            if field == "sample_photos_json" and isinstance(entry, dict):
                if "lx_file_id" in entry:
                    fid = entry["lx_file_id"]
                    if set(entry) != {"lx_file_id"} or type(fid) is not int or fid <= 0:
                        issue(field, path, "invalid_lingxing_reference")
                    else:
                        references.append({**location(field, path + "/lx_file_id"),
                                           "ref_type": "lingxing_file", "lx_file_id": fid,
                                           "access": "business_acl"})
                elif "url" in entry:
                    url(entry["url"], field, path + "/url", required=True)
                else:
                    issue(field, path, "missing_photo_reference")
            elif field == "attachments_json":
                if isinstance(entry, dict) and "url" in entry:
                    url(entry["url"], field, path + "/url", required=True)
                else:
                    issue(field, path, "expected_attachment_object")
            elif isinstance(entry, str):
                url(entry, field, path, required=True)
            else:
                issue(field, path, "expected_url_string")
    return references, issues


def inventory(engine, *, source, after_id=0, limit=100):
    """Read one fixed table by primary-key cursor; do not mutate any data."""
    _arguments(source, after_id, limit)
    table, fields = SOURCES[source]
    with engine.connect() as connection:
        rows = list(connection.execute(text(
            f"SELECT id, {', '.join(fields)} FROM {table} "
            "WHERE id > :after_id ORDER BY id LIMIT :limit"
        ), {"after_id": after_id, "limit": limit}).mappings())
    urls, files, issues = {}, {}, []
    for row in rows:
        references, bad = extract_references(source, row)
        issues.extend(bad)
        for reference in references:
            if reference["ref_type"] == "url":
                urls.setdefault(reference["source_url"], []).append(reference)
            else:
                files.setdefault(reference["lx_file_id"], []).append(reference)
    scanned_through = max((row["id"] for row in rows), default=after_id)
    return {"source": source, "table": table, "rows_scanned": len(rows),
            "scanned_through_id": scanned_through,
            "next_after_id": scanned_through if len(rows) == limit else None,
            "urls": [{"source_url": value, "references": refs} for value, refs in urls.items()],
            "lingxing_files": [{"lx_file_id": value, "references": refs} for value, refs in files.items()],
            "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, choices=tuple(SOURCES))
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)
    try:
        _arguments(args.source, args.after_id, args.limit)
    except ValueError as exc:
        parser.error(str(exc))
    
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    from db_url import build_main_db_url
    engine = create_engine(build_main_db_url(), poolclass=NullPool)
    try:
        report = inventory(engine, source=args.source, after_id=args.after_id, limit=args.limit)
    finally:
        engine.dispose()
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 2 if report["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
