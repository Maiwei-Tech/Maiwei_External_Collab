"""Move legacy Feishu image fields to public image-bed URLs.

This script is safe to re-run. It only writes image-bed URLs into the unified
listing image tables and updates the legacy `fs_data.content_images_bed` cache.
Legacy local `/static` rows are left in place for traceability, but frontend
queries should prefer the image-bed rows inserted here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

from sqlalchemy import text

from listing.constants import (
    FS_DATA_TABLE,
    FS_IMAGE_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
)
from listing.db import get_db_engine, get_listing_db_config
from listing.services import image_cdn


IMAGE_BED_SQL = (
    "image_url LIKE '%imgdd.cc%' OR image_url LIKE '%imgdb.cc%' OR image_url LIKE '%imgdb.cn%' "
    "OR image_url LIKE '%superbed.cc%' OR image_url LIKE '%imgos.cn%'"
)


IMAGE_INSERT = text(
    f"""
    INSERT INTO {LISTING_PRODUCT_IMAGES_TABLE} (
      sku, image_type, image_url_hash, image_url, source_url, provider, file_token,
      image_md5, file_name, file_size, content_type, status, sort_order, is_primary,
      source_table, source_id, uploaded_by, uploaded_at
    )
    VALUES (
      :sku, :image_type, :image_url_hash, :image_url, :source_url, :provider, :file_token,
      :image_md5, :file_name, :file_size, :content_type, 'success', :sort_order, :is_primary,
      :source_table, :source_id, :uploaded_by, :uploaded_at
    )
    ON DUPLICATE KEY UPDATE
      image_url = VALUES(image_url),
      source_url = VALUES(source_url),
      provider = VALUES(provider),
      file_token = COALESCE(VALUES(file_token), file_token),
      image_md5 = COALESCE(VALUES(image_md5), image_md5),
      file_name = COALESCE(VALUES(file_name), file_name),
      file_size = COALESCE(VALUES(file_size), file_size),
      content_type = COALESCE(VALUES(content_type), content_type),
      status = 'success',
      sort_order = VALUES(sort_order),
      is_primary = VALUES(is_primary),
      source_table = VALUES(source_table),
      source_id = VALUES(source_id),
      uploaded_by = COALESCE(VALUES(uploaded_by), uploaded_by),
      uploaded_at = COALESCE(VALUES(uploaded_at), uploaded_at),
      updated_at = NOW()
    """
)


@dataclass
class UploadBudget:
    max_uploads: Optional[int]
    used: int = 0
    lock: Lock = field(default_factory=Lock)

    def allow(self) -> bool:
        with self.lock:
            return self.max_uploads is None or self.used < self.max_uploads

    def consume(self) -> None:
        with self.lock:
            self.used += 1

    def reserve(self) -> bool:
        with self.lock:
            if self.max_uploads is not None and self.used >= self.max_uploads:
                return False
            self.used += 1
            return True


@dataclass
class UploadRateLimiter:
    uploads_per_hour: Optional[int]
    next_at: float = 0.0
    lock: Lock = field(default_factory=Lock)

    def wait(self) -> None:
        if not self.uploads_per_hour or self.uploads_per_hour <= 0:
            return
        min_interval = 3600.0 / float(self.uploads_per_hour)
        with self.lock:
            now = time.monotonic()
            wait_seconds = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + min_interval
        if wait_seconds > 0:
            time.sleep(wait_seconds)


@dataclass(frozen=True)
class UrlWorkItem:
    row_id: Any
    source_id: str
    sku: str
    image_type: str
    image_kind: str
    source_url: str
    sort_order: int
    is_primary: int
    uploaded_by: Optional[str]
    uploaded_at: Any


def _stat(stats: dict[str, int], key: str, amount: int = 1, lock: Optional[Lock] = None) -> None:
    if lock:
        with lock:
            stats[key] = int(stats.get(key) or 0) + amount
        return
    stats[key] = int(stats.get(key) or 0) + amount


def _stats_snapshot(stats: dict[str, int], keys: Iterable[str], lock: Optional[Lock] = None) -> dict[str, int]:
    if lock:
        with lock:
            return {key: int(stats.get(key) or 0) for key in keys}
    return {key: int(stats.get(key) or 0) for key in keys}


def _hash_url(url: str) -> str:
    return hashlib.md5(url.encode("utf-8")).hexdigest()


def _provider(url: str) -> str:
    lower = (url or "").lower()
    if "imgdd." in lower:
        return "imgdd"
    if "imgdb." in lower:
        return "imgdb"
    if "superbed" in lower:
        return "superbed"
    if "imgos." in lower:
        return "imgos"
    return "image_bed"


def _image_type_from_kind(image_kind: Optional[str]) -> str:
    kind = (image_kind or "").lower()
    if "main" in kind or "product_image_locator" in kind or "image_link" in kind:
        return "main"
    if "keyword" in kind:
        return "keyword"
    if "content" in kind or "artwork" in kind:
        return "artwork"
    return "other"


def _collect_urls(value: Any) -> list[str]:
    return image_cdn.collect_image_urls(value)


def _file_token_from_url(url: str) -> Optional[str]:
    try:
        parts = [part for part in urlparse(url or "").path.split("/") if part]
    except Exception:
        return None
    try:
        idx = parts.index("medias")
    except ValueError:
        return None
    if idx + 1 >= len(parts):
        return None
    return parts[idx + 1].strip() or None


def _load_cached_image_bed_maps(engine: Any) -> tuple[dict[str, str], dict[str, str]]:
    by_source: dict[str, str] = {}
    by_token: dict[str, str] = {}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT source_url, file_token, imgbed_url
                FROM {FS_IMAGE_TABLE}
                WHERE status = 'success'
                  AND imgbed_url IS NOT NULL AND TRIM(imgbed_url) <> ''
                  AND (
                    imgbed_url LIKE '%imgdd.cc%' OR imgbed_url LIKE '%imgdb.cc%'
                    OR imgbed_url LIKE '%imgdb.cn%'
                    OR imgbed_url LIKE '%superbed.cc%' OR imgbed_url LIKE '%imgos.cn%'
                  )
                ORDER BY updated_at DESC, id DESC
                """
            )
        ).mappings()
        for row in rows:
            imgbed_url = str(row.get("imgbed_url") or "").strip()
            if not image_cdn.is_image_bed_url(imgbed_url):
                continue
            source_url = str(row.get("source_url") or "").strip()
            file_token = str(row.get("file_token") or "").strip()
            if source_url and source_url not in by_source:
                by_source[source_url] = imgbed_url
            if file_token and file_token not in by_token:
                by_token[file_token] = imgbed_url
    return by_source, by_token


def _to_bed_url(
    engine: Any,
    source_url: str,
    *,
    sku: Optional[str],
    image_kind: str,
    budget: UploadBudget,
    rate_limiter: Optional[UploadRateLimiter],
    dry_run: bool,
    stats: dict[str, int],
    stats_lock: Optional[Lock],
    cached_by_source: dict[str, str],
    cached_by_token: dict[str, str],
) -> Optional[str]:
    if image_cdn.is_image_bed_url(source_url):
        _stat(stats, "already_bed", lock=stats_lock)
        return source_url

    cached = cached_by_source.get(source_url)
    file_token = _file_token_from_url(source_url)
    if not cached and file_token:
        cached = cached_by_token.get(file_token)
    if not cached and source_url.startswith(("/static/", "/api/listing/image-cache/")):
        cached = image_cdn.cached_display_image_bed_url(engine, source_url)
    if cached and image_cdn.is_image_bed_url(cached):
        _stat(stats, "cached_bed", lock=stats_lock)
        return cached

    if dry_run:
        _stat(stats, "would_upload", lock=stats_lock)
        return None
    if not budget.reserve():
        _stat(stats, "skipped_by_budget", lock=stats_lock)
        return None

    _stat(stats, "upload_attempted", lock=stats_lock)
    if rate_limiter:
        rate_limiter.wait()
    bed_url = image_cdn.feishu_url_to_image_bed(
        engine,
        source_url,
        sku=sku,
        image_kind=image_kind,
        prefer_local=True,
    )
    if bed_url and image_cdn.is_image_bed_url(bed_url):
        _stat(stats, "uploaded_bed", lock=stats_lock)
        return bed_url
    _stat(stats, "upload_failed", lock=stats_lock)
    return None


def _image_row(
    *,
    sku: str,
    image_type: str,
    image_url: str,
    source_url: Optional[str],
    source_table: str,
    source_id: str,
    sort_order: int,
    is_primary: int,
    uploaded_by: Optional[str] = None,
    uploaded_at: Any = None,
    file_token: Optional[str] = None,
    image_md5: Optional[str] = None,
    file_name: Optional[str] = None,
    file_size: Any = None,
    content_type: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "sku": sku,
        "image_type": image_type,
        "image_url_hash": _hash_url(image_url),
        "image_url": image_url,
        "source_url": source_url or image_url,
        "provider": _provider(image_url),
        "file_token": file_token,
        "image_md5": image_md5,
        "file_name": file_name,
        "file_size": file_size,
        "content_type": content_type,
        "sort_order": sort_order,
        "is_primary": is_primary,
        "source_table": source_table,
        "source_id": source_id,
        "uploaded_by": uploaded_by,
        "uploaded_at": uploaded_at,
    }


def _flush_images(engine: Any, rows: list[dict[str, Any]], stats: dict[str, int]) -> None:
    if not rows:
        return
    with engine.begin() as conn:
        conn.execute(IMAGE_INSERT, rows)
    stats["image_rows_upserted"] += len(rows)
    rows.clear()


def sync_existing_upload_mappings(engine: Any, *, dry_run: bool = False) -> dict[str, int]:
    stats = {"upload_rows_seen": 0, "upload_rows_inserted": 0}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT id, sku, image_kind, source_url, imgbed_url, file_token, image_md5,
                       file_name, file_size, content_type, uploaded_at, status
                FROM {FS_IMAGE_TABLE}
                WHERE sku IS NOT NULL AND TRIM(sku) <> ''
                  AND status = 'success'
                  AND imgbed_url IS NOT NULL AND TRIM(imgbed_url) <> ''
                  AND (
                    imgbed_url LIKE '%imgdd.cc%' OR imgbed_url LIKE '%imgdb.cc%'
                    OR imgbed_url LIKE '%imgdb.cn%'
                    OR imgbed_url LIKE '%superbed.cc%' OR imgbed_url LIKE '%imgos.cn%'
                  )
                """
            )
        ).mappings().all()

    image_rows: list[dict[str, Any]] = []
    for row in rows:
        stats["upload_rows_seen"] += 1
        sku = str(row.get("sku") or "").strip()
        url = str(row.get("imgbed_url") or "").strip()
        if not sku or not image_cdn.is_image_bed_url(url):
            continue
        image_rows.append(
            _image_row(
                sku=sku,
                image_type=_image_type_from_kind(row.get("image_kind")),
                image_url=url,
                source_url=row.get("source_url"),
                source_table=FS_IMAGE_TABLE,
                source_id=str(row.get("id")),
                sort_order=0,
                is_primary=1 if _image_type_from_kind(row.get("image_kind")) == "main" else 0,
                uploaded_at=row.get("uploaded_at"),
                file_token=row.get("file_token"),
                image_md5=row.get("image_md5"),
                file_name=row.get("file_name"),
                file_size=row.get("file_size"),
                content_type=row.get("content_type"),
            )
        )
    stats["upload_rows_inserted"] = len(image_rows)
    if not dry_run:
        _flush_images(engine, image_rows, {"image_rows_upserted": 0})
    return stats


def _convert_field_urls(
    engine: Any,
    *,
    sku: str,
    raw_value: Any,
    image_kind: str,
    budget: UploadBudget,
    dry_run: bool,
    stats: dict[str, int],
    cached_by_source: dict[str, str],
    cached_by_token: dict[str, str],
    rate_limiter: Optional[UploadRateLimiter] = None,
    stats_lock: Optional[Lock] = None,
) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for source_url in _collect_urls(raw_value):
        stats["source_urls_seen"] += 1
        bed_url = _to_bed_url(
            engine,
            source_url,
            sku=sku,
            image_kind=image_kind,
            budget=budget,
            rate_limiter=rate_limiter,
            dry_run=dry_run,
            stats=stats,
            stats_lock=stats_lock,
            cached_by_source=cached_by_source,
            cached_by_token=cached_by_token,
        )
        if bed_url:
            result.append((source_url, bed_url))
    return result


def _process_work_items(
    engine: Any,
    items: list[UrlWorkItem],
    *,
    budget: UploadBudget,
    rate_limiter: Optional[UploadRateLimiter],
    dry_run: bool,
    stats: dict[str, int],
    stats_lock: Lock,
    cached_by_source: dict[str, str],
    cached_by_token: dict[str, str],
    concurrency: int,
    log_every: int,
    phase: str,
) -> dict[str, Optional[str]]:
    unique: dict[str, UrlWorkItem] = {}
    for item in items:
        if item.source_url and item.source_url not in unique:
            unique[item.source_url] = item
    if not unique:
        return {}

    total = len(unique)
    started = time.monotonic()
    results: dict[str, Optional[str]] = {}
    max_workers = max(1, int(concurrency or 1))

    def convert(item: UrlWorkItem) -> Optional[str]:
        return _to_bed_url(
            engine,
            item.source_url,
            sku=item.sku,
            image_kind=item.image_kind,
            budget=budget,
            rate_limiter=rate_limiter,
            dry_run=dry_run,
            stats=stats,
            stats_lock=stats_lock,
            cached_by_source=cached_by_source,
            cached_by_token=cached_by_token,
        )

    def log(done: int) -> None:
        if not log_every or done % log_every != 0:
            return
        elapsed = max(0.1, time.monotonic() - started)
        snap = _stats_snapshot(
            stats,
            ("upload_attempted", "uploaded_bed", "upload_failed", "cached_bed", "already_bed"),
            stats_lock,
        )
        print(
            f"[image-bed-migration] {phase} urls {done}/{total} "
            f"attempted={snap['upload_attempted']} uploaded={snap['uploaded_bed']} "
            f"failed={snap['upload_failed']} cached={snap['cached_bed']} "
            f"already={snap['already_bed']} rate={done / elapsed:.1f} urls/s"
        )

    if max_workers == 1:
        for done, item in enumerate(unique.values(), start=1):
            results[item.source_url] = convert(item)
            log(done)
        return results

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(convert, item): item.source_url for item in unique.values()}
        for done, future in enumerate(as_completed(futures), start=1):
            source_url = futures[future]
            try:
                results[source_url] = future.result()
            except Exception as exc:
                _stat(stats, "upload_failed", lock=stats_lock)
                results[source_url] = None
                print(f"[image-bed-migration] {phase} failed source={source_url[:120]} error={exc}")
            log(done)
    return results


def _append_image_rows_from_items(
    image_rows: list[dict[str, Any]],
    content_bed_by_row: dict[Any, list[tuple[int, str]]],
    items: list[UrlWorkItem],
    bed_by_source: dict[str, Optional[str]],
) -> None:
    for item in items:
        bed_url = bed_by_source.get(item.source_url)
        if not bed_url:
            continue
        image_rows.append(
            _image_row(
                sku=item.sku,
                image_type=item.image_type,
                image_url=bed_url,
                source_url=item.source_url,
                source_table=FS_DATA_TABLE,
                source_id=item.source_id,
                sort_order=item.sort_order,
                is_primary=item.is_primary,
                uploaded_by=item.uploaded_by,
                uploaded_at=item.uploaded_at,
            )
        )
        if item.image_type == "artwork":
            content_bed_by_row.setdefault(item.row_id, []).append((item.sort_order, bed_url))


def _unique_bed_urls(pairs: list[tuple[int, str]]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for _order, url in sorted(pairs, key=lambda pair: pair[0]):
        if url in seen:
            continue
        seen.add(url)
        out.append(url)
    return out


def sync_fs_data_image_fields(
    engine: Any,
    *,
    dry_run: bool = False,
    row_limit: Optional[int] = None,
    max_uploads: Optional[int] = None,
    uploads_per_hour: Optional[int] = None,
    concurrency: int = 1,
    log_every: int = 100,
    skus: Optional[Iterable[str]] = None,
) -> dict[str, int]:
    image_cdn.ensure_content_images_bed_column(engine)
    stats = {
        "fs_rows_seen": 0,
        "source_urls_seen": 0,
        "already_bed": 0,
        "cached_bed": 0,
        "would_upload": 0,
        "upload_attempted": 0,
        "uploaded_bed": 0,
        "upload_failed": 0,
        "skipped_by_budget": 0,
        "content_bed_updates": 0,
        "image_rows_upserted": 0,
    }
    budget = UploadBudget(max_uploads=max_uploads)
    rate_limiter = UploadRateLimiter(uploads_per_hour=uploads_per_hour)
    stats_lock = Lock()
    cached_by_source, cached_by_token = _load_cached_image_bed_maps(engine)
    sku_filter = sorted({str(sku).strip() for sku in (skus or []) if str(sku).strip()})
    params: dict[str, Any] = {}
    sql = (
        f"""
        SELECT id, sku, record_id, designer, image_uploaded_at, main_images, image_link,
               content_images, content_images_bed, keyword_screenshot, keyword_screenshot2
        FROM {FS_DATA_TABLE}
        WHERE sku IS NOT NULL AND TRIM(sku) <> ''
        """
    )
    if sku_filter:
        placeholders = []
        for idx, sku in enumerate(sku_filter):
            key = f"sku_{idx}"
            placeholders.append(f":{key}")
            params[key] = sku
        sql += f" AND sku IN ({', '.join(placeholders)})\n"
    sql += " ORDER BY id"
    if row_limit:
        sql += f" LIMIT {int(row_limit)}"
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(text(sql), params).mappings().all()]

    work_items: list[UrlWorkItem] = []
    fallback_content_items_by_row: dict[Any, list[UrlWorkItem]] = {}

    def make_items(
        *,
        row_id: Any,
        source_id: str,
        sku: str,
        image_type: str,
        image_kind: str,
        urls: list[str],
        is_primary: int,
        uploaded_by: Optional[str],
        uploaded_at: Any,
    ) -> list[UrlWorkItem]:
        return [
            UrlWorkItem(
                row_id=row_id,
                source_id=source_id,
                sku=sku,
                image_type=image_type,
                image_kind=image_kind,
                source_url=url,
                sort_order=order,
                is_primary=is_primary,
                uploaded_by=uploaded_by,
                uploaded_at=uploaded_at,
            )
            for order, url in enumerate(urls)
        ]

    for row in rows:
        sku = str(row.get("sku") or "").strip()
        if not sku:
            continue
        stats["fs_rows_seen"] += 1
        row_id = row.get("id")
        source_id = str(row.get("id"))
        uploaded_by = str(row.get("designer") or "").strip() or None
        uploaded_at = row.get("image_uploaded_at")

        field_specs = (
            ("main", "main_images", row.get("main_images"), 1),
            ("main", "image_link", row.get("image_link"), 1),
            ("keyword", "keyword_screenshot", row.get("keyword_screenshot"), 0),
            ("keyword", "keyword_screenshot2", row.get("keyword_screenshot2"), 0),
        )
        for image_type, image_kind, raw_value, is_primary in field_specs:
            urls = _collect_urls(raw_value)
            stats["source_urls_seen"] += len(urls)
            work_items.extend(
                make_items(
                    row_id=row_id,
                    source_id=source_id,
                    sku=sku,
                    image_type=image_type,
                    image_kind=image_kind,
                    urls=urls,
                    is_primary=is_primary,
                    uploaded_by=uploaded_by,
                    uploaded_at=uploaded_at,
                )
            )

        content_urls = _collect_urls(row.get("content_images"))
        if content_urls:
            stats["source_urls_seen"] += len(content_urls)
            work_items.extend(
                make_items(
                    row_id=row_id,
                    source_id=source_id,
                    sku=sku,
                    image_type="artwork",
                    image_kind="content_images",
                    urls=content_urls,
                    is_primary=0,
                    uploaded_by=uploaded_by,
                    uploaded_at=uploaded_at,
                )
            )
            fallback_urls = _collect_urls(row.get("content_images_bed"))
            if fallback_urls:
                fallback_content_items_by_row[row_id] = make_items(
                    row_id=row_id,
                    source_id=source_id,
                    sku=sku,
                    image_type="artwork",
                    image_kind="content_images_bed",
                    urls=fallback_urls,
                    is_primary=0,
                    uploaded_by=uploaded_by,
                    uploaded_at=uploaded_at,
                )
        else:
            bed_cache_urls = _collect_urls(row.get("content_images_bed"))
            stats["source_urls_seen"] += len(bed_cache_urls)
            work_items.extend(
                make_items(
                    row_id=row_id,
                    source_id=source_id,
                    sku=sku,
                    image_type="artwork",
                    image_kind="content_images_bed",
                    urls=bed_cache_urls,
                    is_primary=0,
                    uploaded_by=uploaded_by,
                    uploaded_at=uploaded_at,
                )
            )

    bed_by_source = _process_work_items(
        engine,
        work_items,
        budget=budget,
        rate_limiter=rate_limiter,
        dry_run=dry_run,
        stats=stats,
        stats_lock=stats_lock,
        cached_by_source=cached_by_source,
        cached_by_token=cached_by_token,
        concurrency=concurrency,
        log_every=log_every,
        phase="fs_data",
    )

    image_rows: list[dict[str, Any]] = []
    content_bed_by_row: dict[Any, list[tuple[int, str]]] = {}
    _append_image_rows_from_items(image_rows, content_bed_by_row, work_items, bed_by_source)

    fallback_items: list[UrlWorkItem] = []
    for row_id, items in fallback_content_items_by_row.items():
        if row_id not in content_bed_by_row:
            fallback_items.extend(items)
    if fallback_items:
        stats["source_urls_seen"] += len(fallback_items)
        fallback_known = {
            item.source_url: bed_by_source[item.source_url]
            for item in fallback_items
            if item.source_url in bed_by_source
        }
        fallback_missing = [item for item in fallback_items if item.source_url not in fallback_known]
        fallback_bed_by_source = dict(fallback_known)
        fallback_bed_by_source.update(
            _process_work_items(
                engine,
                fallback_missing,
                budget=budget,
                rate_limiter=rate_limiter,
                dry_run=dry_run,
                stats=stats,
                stats_lock=stats_lock,
                cached_by_source=cached_by_source,
                cached_by_token=cached_by_token,
                concurrency=concurrency,
                log_every=log_every,
                phase="content_bed_fallback",
            )
        )
        _append_image_rows_from_items(
            image_rows,
            content_bed_by_row,
            fallback_items,
            fallback_bed_by_source,
        )

    content_payloads = {
        row_id: json.dumps(_unique_bed_urls(pairs), ensure_ascii=False)
        for row_id, pairs in content_bed_by_row.items()
        if pairs
    }
    stats["content_bed_updates"] += len(content_payloads)
    if not dry_run and content_payloads:
        with engine.begin() as conn:
            for row_id, payload in content_payloads.items():
                conn.execute(
                    text(
                        f"""
                        UPDATE {FS_DATA_TABLE}
                        SET content_images_bed = :payload
                        WHERE id = :id
                        """
                    ),
                    {"payload": payload, "id": row_id},
                )

    if not dry_run:
        batch: list[dict[str, Any]] = []
        for image_row in image_rows:
            batch.append(image_row)
            if len(batch) >= 500:
                _flush_images(engine, batch, stats)
        _flush_images(engine, batch, stats)
    else:
        stats["image_rows_upserted"] += len(image_rows)
    return stats

def refresh_master_and_task_status(engine: Any, *, dry_run: bool = False) -> dict[str, int]:
    stats = {"master_main_updated": 0, "master_artwork_done": 0, "task_artwork_done": 0}
    if dry_run:
        return stats
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE} m
                SET main_image_url = (
                    SELECT pi.image_url
                    FROM {LISTING_PRODUCT_IMAGES_TABLE} pi
                    WHERE pi.sku = m.sku
                      AND pi.image_type = 'main'
                      AND pi.status = 'success'
                      AND ({IMAGE_BED_SQL})
                    ORDER BY pi.is_primary DESC, pi.sort_order ASC, pi.id ASC
                    LIMIT 1
                ),
                updated_at = NOW()
                WHERE EXISTS (
                    SELECT 1
                    FROM {LISTING_PRODUCT_IMAGES_TABLE} pi
                    WHERE pi.sku = m.sku
                      AND pi.image_type = 'main'
                      AND pi.status = 'success'
                      AND ({IMAGE_BED_SQL})
                )
                  AND (
                    m.main_image_url IS NULL OR TRIM(m.main_image_url) = ''
                    OR (
                      m.main_image_url NOT LIKE '%imgdd.cc%'
                      AND m.main_image_url NOT LIKE '%imgdb.cc%'
                      AND m.main_image_url NOT LIKE '%imgdb.cn%'
                      AND m.main_image_url NOT LIKE '%superbed.cc%'
                      AND m.main_image_url NOT LIKE '%imgos.cn%'
                    )
                  )
                """
            )
        )
        stats["master_main_updated"] = int(result.rowcount or 0)

        result = conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE} m
                SET artwork_status = 'done',
                    image_uploaded_at = COALESCE(image_uploaded_at, NOW()),
                    updated_at = NOW()
                WHERE EXISTS (
                    SELECT 1
                    FROM {LISTING_PRODUCT_IMAGES_TABLE} pi
                    WHERE pi.sku = m.sku
                      AND pi.image_type = 'artwork'
                      AND pi.status = 'success'
                      AND ({IMAGE_BED_SQL})
                )
                  AND artwork_status <> 'done'
                """
            )
        )
        stats["master_artwork_done"] = int(result.rowcount or 0)

        result = conn.execute(
            text(
                f"""
                UPDATE {LISTING_ARTWORK_TASKS_TABLE} t
                SET task_status = 'done',
                    image_uploaded_at = COALESCE(image_uploaded_at, NOW()),
                    completed_at = COALESCE(completed_at, NOW()),
                    updated_at = NOW()
                WHERE EXISTS (
                    SELECT 1
                    FROM {LISTING_PRODUCT_IMAGES_TABLE} pi
                    WHERE pi.sku = t.sku
                      AND pi.image_type = 'artwork'
                      AND pi.status = 'success'
                      AND ({IMAGE_BED_SQL})
                )
                  AND task_status <> 'done'
                """
            )
        )
        stats["task_artwork_done"] = int(result.rowcount or 0)
    return stats


def gap_summary(engine: Any) -> dict[str, int]:
    with engine.connect() as conn:
        items = {
            "fs_content_rows": f"""
                SELECT COUNT(*) FROM {FS_DATA_TABLE}
                WHERE content_images IS NOT NULL
                  AND TRIM(content_images) NOT IN ('', '[]', 'null', 'NULL')
            """,
            "fs_content_bed_rows": f"""
                SELECT COUNT(*) FROM {FS_DATA_TABLE}
                WHERE content_images_bed IS NOT NULL
                  AND TRIM(content_images_bed) NOT IN ('', '[]', 'null', 'NULL')
            """,
            "lpi_main_bed_skus": f"""
                SELECT COUNT(DISTINCT sku) FROM {LISTING_PRODUCT_IMAGES_TABLE}
                WHERE image_type='main' AND status='success' AND ({IMAGE_BED_SQL})
            """,
            "lpi_artwork_bed_skus": f"""
                SELECT COUNT(DISTINCT sku) FROM {LISTING_PRODUCT_IMAGES_TABLE}
                WHERE image_type='artwork' AND status='success' AND ({IMAGE_BED_SQL})
            """,
            "lpi_local_success_rows": f"""
                SELECT COUNT(*) FROM {LISTING_PRODUCT_IMAGES_TABLE}
                WHERE status='success'
                  AND (image_url LIKE '/static/%' OR image_url LIKE '/api/listing/image-cache/%')
            """,
            "master_non_bed_main": f"""
                SELECT COUNT(*) FROM {LISTING_PRODUCT_MASTER_TABLE}
                WHERE main_image_url IS NOT NULL AND TRIM(main_image_url) <> ''
                  AND main_image_url NOT LIKE '%imgdd.cc%'
                  AND main_image_url NOT LIKE '%imgdb.cc%'
                  AND main_image_url NOT LIKE '%imgdb.cn%'
                  AND main_image_url NOT LIKE '%superbed.cc%'
                  AND main_image_url NOT LIKE '%imgos.cn%'
            """,
        }
        return {name: int(conn.execute(text(sql)).scalar() or 0) for name, sql in items.items()}


def run_image_bed_migration(
    *,
    dry_run: bool = False,
    row_limit: Optional[int] = None,
    max_uploads: Optional[int] = None,
    uploads_per_hour: Optional[int] = None,
    concurrency: int = 1,
    log_every: int = 100,
    skus: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    engine = get_db_engine()
    before = gap_summary(engine)
    upload_stats = sync_existing_upload_mappings(engine, dry_run=dry_run)
    fs_stats = sync_fs_data_image_fields(
        engine,
        dry_run=dry_run,
        row_limit=row_limit,
        max_uploads=max_uploads,
        uploads_per_hour=uploads_per_hour,
        concurrency=concurrency,
        log_every=log_every,
        skus=skus,
    )
    refresh_stats = refresh_master_and_task_status(engine, dry_run=dry_run)
    after = gap_summary(engine)
    return {
        "target": {k: get_listing_db_config().get(k) for k in ("host", "port", "database", "username")},
        "dry_run": dry_run,
        "uploads_per_hour": uploads_per_hour,
        "concurrency": concurrency,
        "before": before,
        "upload_mapping": upload_stats,
        "fs_data": fs_stats,
        "refresh": refresh_stats,
        "after": after,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--row-limit", type=int, default=None)
    parser.add_argument("--max-uploads", type=int, default=None)
    parser.add_argument("--uploads-per-hour", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--log-every", type=int, default=100)
    parser.add_argument("--sku", action="append", default=[], help="只处理指定 SKU；可重复传入，或用逗号分隔")
    args = parser.parse_args()
    sku_filter = []
    for raw in args.sku:
        sku_filter.extend(part.strip() for part in str(raw).split(",") if part.strip())
    result = run_image_bed_migration(
        dry_run=args.dry_run,
        row_limit=args.row_limit,
        max_uploads=args.max_uploads,
        uploads_per_hour=args.uploads_per_hour,
        concurrency=args.concurrency,
        log_every=args.log_every,
        skus=sku_filter or None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
