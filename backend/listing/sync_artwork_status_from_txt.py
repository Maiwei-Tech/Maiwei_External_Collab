from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from listing.constants import (
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    PRODUCTS_TABLE,
)
from listing.db import get_db_engine


INVALID_PERSON_NAMES = {
    "",
    "-",
    ".",
    "无",
    "不做",
    "先不做",
    "未分配",
    "待分配",
}
NOT_REQUIRED_MARKERS = ("不做", "先不做", "不做图")
SKU_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,}$")
VARIANT_SUFFIX_RE = re.compile(r"-\d+$")


@dataclass(frozen=True)
class ArtworkImportRow:
    line_no: int
    sku: str
    developer: Optional[str]
    team: Optional[str]
    designer: Optional[str]
    raw_designer: Optional[str]
    raw_done_at: Optional[str]
    raw_sets: Optional[str]
    task_status: str
    artwork_required: int
    required_sets: Optional[int]
    completed_sets: int
    image_uploaded_at: Optional[datetime]
    completed_at: Optional[datetime]
    note: Optional[str]
    inherited_from: Optional[str] = None


def _clean(value: Any) -> str:
    return str(value or "").strip().strip('"').strip()


def _is_valid_sku(value: str) -> bool:
    sku = _clean(value).upper()
    return bool(SKU_RE.match(sku)) and not sku.isdigit() and any(ch.isalpha() for ch in sku)


def _valid_person_name(value: str) -> Optional[str]:
    name = _clean(value)
    if name in INVALID_PERSON_NAMES:
        return None
    if len(name) < 2 or len(name) > 30:
        return None
    if "做一套" in name or "尺码表" in name:
        return None
    return name


def _has_not_required_marker(*values: str) -> bool:
    joined = " ".join(_clean(v) for v in values)
    return any(marker in joined for marker in NOT_REQUIRED_MARKERS)


def parse_completion_datetime(raw_value: str, sku: str) -> Optional[datetime]:
    raw = _clean(raw_value)
    if not raw or raw in {"-", "."} or _has_not_required_marker(raw):
        return None

    compact_match = re.search(r"(?<!\d)2[./-](25|26)[./-](\d{1,2})[./-](\d{1,2})(?!\d)", raw)
    if compact_match:
        year = int(f"20{compact_match.group(1)}")
        month = int(compact_match.group(2))
        day = int(compact_match.group(3))
        return datetime(year, month, day, 12, 0, 0)

    match = re.search(r"(?<!\d)(20\d{2}|202)[./-](\d{1,2})(?:[./-](\d{1,2}))?", raw)
    if not match:
        return None

    year_raw, month_raw, day_raw = match.groups()
    if year_raw == "202":
        year = 2026 if "26" in sku[:8] else 2025
    else:
        year = int(year_raw)
    day = int(day_raw or "1")
    return datetime(year, int(month_raw), day, 12, 0, 0)


def parse_sets(raw_value: str) -> Tuple[int, Optional[str]]:
    raw = _clean(raw_value)
    if not raw or raw in {"-", "."} or _has_not_required_marker(raw):
        return 1, raw or None

    numbers = re.findall(r"\d+(?:\.\d+)?", raw)
    if not numbers:
        return 1, raw

    value = float(numbers[-1] if "优化" in raw else numbers[0])
    if value <= 0:
        return 1, raw
    return max(1, int(math.ceil(value))), raw


def parse_import_row(line_no: int, columns: Sequence[str]) -> ArtworkImportRow:
    padded = list(columns[:6]) + [""] * max(0, 6 - len(columns))
    sku = _clean(padded[0]).upper()
    developer_raw = _clean(padded[1])
    team = _clean(padded[2]) or None
    designer_raw = _clean(padded[3])
    done_raw = _clean(padded[4])
    sets_raw = _clean(padded[5])

    if not _is_valid_sku(sku):
        raise ValueError(f"line {line_no}: invalid sku {sku!r}")

    developer = _valid_person_name(developer_raw)
    designer = _valid_person_name(designer_raw)
    not_required = _has_not_required_marker(designer_raw, done_raw, sets_raw)
    completed_at = parse_completion_datetime(done_raw, sku)
    required_sets, normalized_sets_raw = parse_sets(sets_raw)

    note = None
    if done_raw and completed_at is None and not not_required:
        note = f"作图完成时间原始值: {done_raw}"

    if not_required:
        task_status = "not_required"
        artwork_required = 0
        image_uploaded_at = None
        completed_sets = 0
        required_sets_out = None
    elif completed_at is not None:
        task_status = "done"
        artwork_required = 1
        image_uploaded_at = completed_at
        completed_sets = required_sets
        required_sets_out = required_sets
    elif designer:
        task_status = "assigned"
        artwork_required = 1
        image_uploaded_at = None
        completed_sets = 0
        required_sets_out = required_sets
    else:
        task_status = "unassigned"
        artwork_required = 1
        image_uploaded_at = None
        completed_sets = 0
        required_sets_out = required_sets

    return ArtworkImportRow(
        line_no=line_no,
        sku=sku,
        developer=developer,
        team=team,
        designer=designer,
        raw_designer=designer_raw or None,
        raw_done_at=done_raw or None,
        raw_sets=normalized_sets_raw,
        task_status=task_status,
        artwork_required=artwork_required,
        required_sets=required_sets_out,
        completed_sets=completed_sets,
        image_uploaded_at=image_uploaded_at,
        completed_at=completed_at,
        note=note,
    )


def load_import_rows(file_path: Path) -> Tuple[List[ArtworkImportRow], List[Tuple[int, str]]]:
    parsed: List[ArtworkImportRow] = []
    skipped: List[Tuple[int, str]] = []
    for line_no, line in enumerate(file_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        columns = line.split("\t")
        try:
            row = parse_import_row(line_no, columns)
        except ValueError as exc:
            skipped.append((line_no, str(exc)))
            continue
        parsed.append(row)

    by_sku: Dict[str, ArtworkImportRow] = {}
    for row in parsed:
        by_sku[row.sku] = _pick_stronger_row(by_sku.get(row.sku), row)

    inherited: Dict[str, ArtworkImportRow] = {}
    for sku, row in by_sku.items():
        base_sku = VARIANT_SUFFIX_RE.sub("", sku)
        parent = by_sku.get(base_sku)
        if (
            parent
            and parent.sku != sku
            and row.task_status in {"assigned", "unassigned"}
            and parent.task_status in {"done", "assigned", "not_required"}
        ):
            inherited[sku] = replace(
                row,
                task_status=parent.task_status,
                artwork_required=parent.artwork_required,
                required_sets=parent.required_sets,
                completed_sets=parent.completed_sets if parent.task_status == "done" else 0,
                image_uploaded_at=parent.image_uploaded_at,
                completed_at=parent.completed_at,
                designer=parent.designer or row.designer,
                raw_designer=row.raw_designer or parent.raw_designer,
                note=_join_notes(row.note, f"继承父SKU {parent.sku} 作图状态"),
                inherited_from=parent.sku,
            )
        else:
            inherited[sku] = row

    return list(inherited.values()), skipped


def _pick_stronger_row(old: Optional[ArtworkImportRow], new: ArtworkImportRow) -> ArtworkImportRow:
    if old is None:
        return new
    if (new.image_uploaded_at or datetime.min) > (old.image_uploaded_at or datetime.min):
        return new
    if (new.image_uploaded_at or None) == (old.image_uploaded_at or None):
        rank = {"done": 4, "not_required": 3, "assigned": 2, "unassigned": 1}
        if (rank.get(new.task_status, 0), new.line_no) >= (rank.get(old.task_status, 0), old.line_no):
            return new
    return old


def _join_notes(*notes: Optional[str]) -> Optional[str]:
    cleaned = [n for n in notes if n]
    return "；".join(cleaned) if cleaned else None


def _json_detail(row: ArtworkImportRow) -> str:
    return json.dumps(
        {
            "source": "artwork_status_txt_import",
            "line_no": row.line_no,
            "team": row.team,
            "raw_designer": row.raw_designer,
            "raw_done_at": row.raw_done_at,
            "raw_sets": row.raw_sets,
            "inherited_from": row.inherited_from,
        },
        ensure_ascii=False,
    )


def summarize_rows(rows: Sequence[ArtworkImportRow], skipped: Sequence[Tuple[int, str]]) -> Dict[str, Any]:
    status_counts: Dict[str, int] = {}
    designer_counts: Dict[str, int] = {}
    month_counts: Dict[str, int] = {}
    for row in rows:
        status_counts[row.task_status] = status_counts.get(row.task_status, 0) + 1
        if row.designer:
            designer_counts[row.designer] = designer_counts.get(row.designer, 0) + 1
        if row.image_uploaded_at:
            key = row.image_uploaded_at.strftime("%Y-%m")
            month_counts[key] = month_counts.get(key, 0) + 1
    return {
        "rows": len(rows),
        "skipped": len(skipped),
        "status_counts": dict(sorted(status_counts.items())),
        "designer_counts": dict(sorted(designer_counts.items(), key=lambda item: item[1], reverse=True)[:12]),
        "month_counts": dict(sorted(month_counts.items())),
        "inherited_rows": sum(1 for row in rows if row.inherited_from),
    }


def sync_rows(
    engine: Engine,
    rows: Sequence[ArtworkImportRow],
    *,
    execute: bool,
    backup: bool = True,
) -> Dict[str, Any]:
    skus = [row.sku for row in rows]
    if not skus:
        return {"execute": execute, "rows": 0}

    backup_suffix = datetime.now().strftime("%Y%m%d_%H%M%S")
    with engine.begin() as conn:
        from listing.services.artwork_legacy_guard import unmanaged_rows
        _, protected = unmanaged_rows(conn, [{"sku": row.sku} for row in rows])
        rows = [row for row in rows if row.sku not in set(protected)]
        skus = [row.sku for row in rows]
        if not skus:
            return {"execute": execute, "rows": 0, "protected_skus": protected}
        existing_master = _fetch_existing_skus(conn, LISTING_PRODUCT_MASTER_TABLE, skus)
        existing_product = _fetch_existing_skus(conn, PRODUCTS_TABLE, skus)
        existing_task = _fetch_existing_skus(conn, LISTING_ARTWORK_TASKS_TABLE, skus)
        if execute and backup:
            _backup_table(conn, LISTING_PRODUCT_MASTER_TABLE, skus, backup_suffix)
            _backup_table(conn, LISTING_ARTWORK_TASKS_TABLE, skus, backup_suffix)

        if not execute:
            return {
                "execute": False,
                "protected_skus": protected,
                "rows": len(rows),
                "matched_master": len(existing_master),
                "matched_productList": len(existing_product),
                "matched_task": len(existing_task),
                "matched_any": len(existing_master | existing_product | existing_task),
                "missing_all": sorted(set(skus) - (existing_master | existing_product | existing_task))[:100],
            }

        task_payload = [_task_payload(row) for row in rows]
        conn.execute(text(_TASK_UPSERT_SQL), task_payload)

        master_payload = [_master_payload(row) for row in rows if row.sku in existing_master]
        if master_payload:
            conn.execute(text(_MASTER_UPDATE_SQL), master_payload)

        event_payload = [_event_payload(row) for row in rows]
        conn.execute(text(_EVENT_UPSERT_SQL), event_payload)

    return {
        "execute": True,
        "protected_skus": protected,
        "rows": len(rows),
        "upserted_tasks": len(rows),
        "updated_master": len(master_payload),
        "events": len(event_payload),
        "matched_master": len(existing_master),
        "matched_productList": len(existing_product),
        "matched_task": len(existing_task),
        "matched_any": len(existing_master | existing_product | existing_task),
        "missing_all": sorted(set(skus) - (existing_master | existing_product | existing_task))[:100],
        "backup_suffix": backup_suffix if backup else None,
    }


def _fetch_existing_skus(conn: Any, table: str, skus: Sequence[str]) -> set[str]:
    existing: set[str] = set()
    stmt = text(f"SELECT sku FROM {table} WHERE sku IN :skus").bindparams(bindparam("skus", expanding=True))
    for chunk in _chunks(list(skus), 800):
        existing.update(row[0] for row in conn.execute(stmt, {"skus": chunk}).all())
    return existing


def _backup_table(conn: Any, table: str, skus: Sequence[str], suffix: str) -> None:
    backup_table = f"{table}_backup_artwork_txt_{suffix}"
    conn.execute(text(f"CREATE TABLE IF NOT EXISTS {backup_table} LIKE {table}"))
    stmt = text(f"INSERT IGNORE INTO {backup_table} SELECT * FROM {table} WHERE sku IN :skus").bindparams(
        bindparam("skus", expanding=True)
    )
    for chunk in _chunks(list(skus), 800):
        conn.execute(stmt, {"skus": chunk})


def _chunks(values: List[str], size: int) -> Iterable[List[str]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _task_payload(row: ArtworkImportRow) -> Dict[str, Any]:
    return {
        "sku": row.sku,
        "task_status": row.task_status,
        "developer": row.developer,
        "designer": row.designer,
        "artwork_required": row.artwork_required,
        "required_sets": row.required_sets,
        "completed_sets": row.completed_sets,
        "image_uploaded_at": row.image_uploaded_at,
        "completed_at": row.completed_at,
        "assigned_at": datetime.now() if row.task_status == "assigned" else None,
        "confirmed_at": datetime.now() if row.artwork_required == 1 else None,
        "source_record_id": f"artwork_txt:{row.sku}",
        "note": row.note,
        "source_json": _json_detail(row),
    }


def _master_payload(row: ArtworkImportRow) -> Dict[str, Any]:
    return {
        "sku": row.sku,
        "artwork_status": row.task_status,
        "designer": row.designer,
        "artwork_required": row.artwork_required,
        "artwork_required_sets": row.required_sets,
        "image_completed_sets": row.completed_sets,
        "image_uploaded_at": row.image_uploaded_at,
        "source_json": _json_detail(row),
    }


def _event_payload(row: ArtworkImportRow) -> Dict[str, Any]:
    return {
        "sku": row.sku,
        "source_key": f"artwork_status_txt_import:{row.sku}:{row.line_no}",
        "actor": "system",
        "event_title": "历史作图状态同步",
        "event_detail": _json_detail(row),
        "occurred_at": row.image_uploaded_at or datetime.now(),
    }


_TASK_UPSERT_SQL = f"""
INSERT INTO {LISTING_ARTWORK_TASKS_TABLE} (
    sku, task_status, developer, designer, artwork_required, required_sets, completed_sets,
    image_uploaded_at, assigned_at, confirmed_at, completed_at, source_record_id, note, source_json
) VALUES (
    :sku, :task_status, :developer, :designer, :artwork_required, :required_sets, :completed_sets,
    :image_uploaded_at, :assigned_at, :confirmed_at, :completed_at, :source_record_id, :note, JSON_EXTRACT(:source_json, '$')
)
ON DUPLICATE KEY UPDATE
    task_status = CASE
        WHEN VALUES(task_status) IN ('done', 'not_required') THEN VALUES(task_status)
        WHEN task_status IN ('done', 'completed', '已完成', '已发送')
          OR image_uploaded_at IS NOT NULL
          OR completed_at IS NOT NULL
        THEN task_status
        ELSE VALUES(task_status)
    END,
    developer = COALESCE(VALUES(developer), developer),
    designer = CASE
        WHEN (task_status IN ('done', 'completed', '已完成', '已发送')
              OR image_uploaded_at IS NOT NULL
              OR completed_at IS NOT NULL)
          AND VALUES(designer) IS NULL
        THEN designer
        ELSE VALUES(designer)
    END,
    artwork_required = VALUES(artwork_required),
    required_sets = COALESCE(VALUES(required_sets), required_sets),
    completed_sets = CASE
        WHEN VALUES(task_status) = 'done' THEN VALUES(completed_sets)
        WHEN task_status IN ('done', 'completed', '已完成', '已发送')
          OR image_uploaded_at IS NOT NULL
          OR completed_at IS NOT NULL
        THEN completed_sets
        ELSE VALUES(completed_sets)
    END,
    image_uploaded_at = COALESCE(VALUES(image_uploaded_at), image_uploaded_at),
    completed_at = COALESCE(VALUES(completed_at), completed_at),
    assigned_at = COALESCE(VALUES(assigned_at), assigned_at),
    confirmed_at = COALESCE(VALUES(confirmed_at), confirmed_at),
    source_record_id = VALUES(source_record_id),
    note = VALUES(note),
    source_json = VALUES(source_json)
"""

_MASTER_UPDATE_SQL = f"""
UPDATE {LISTING_PRODUCT_MASTER_TABLE}
SET artwork_status = CASE
        WHEN :artwork_status IN ('done', 'not_required') THEN :artwork_status
        WHEN artwork_status IN ('done', 'completed', '已完成', '已发送')
          OR image_uploaded_at IS NOT NULL
        THEN artwork_status
        ELSE :artwork_status
    END,
    designer = CASE
        WHEN (artwork_status IN ('done', 'completed', '已完成', '已发送')
              OR image_uploaded_at IS NOT NULL)
          AND :designer IS NULL
        THEN designer
        ELSE :designer
    END,
    artwork_required = :artwork_required,
    artwork_required_sets = COALESCE(:artwork_required_sets, artwork_required_sets),
    image_completed_sets = CASE
        WHEN :artwork_status = 'done' THEN :image_completed_sets
        WHEN artwork_status IN ('done', 'completed', '已完成', '已发送')
          OR image_uploaded_at IS NOT NULL
        THEN image_completed_sets
        ELSE :image_completed_sets
    END,
    image_uploaded_at = COALESCE(:image_uploaded_at, image_uploaded_at),
    source_json = JSON_SET(
        COALESCE(source_json, JSON_OBJECT()),
        '$.artwork_status_txt_import',
        JSON_EXTRACT(:source_json, '$')
    )
WHERE sku = :sku
"""

_EVENT_UPSERT_SQL = f"""
INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
) VALUES (
    :sku, 'ARTWORK_STATUS_IMPORT', :source_key, :actor, :event_title, JSON_EXTRACT(:event_detail, '$'), :occurred_at
)
ON DUPLICATE KEY UPDATE
    event_detail = VALUES(event_detail),
    occurred_at = VALUES(occurred_at)
"""


def _default_desktop_txt() -> Path:
    candidates = [p for p in Path.home().joinpath("Desktop").glob("*.txt") if p.is_file()]
    if not candidates:
        raise FileNotFoundError("Desktop 下没有 txt 文件")
    return max(candidates, key=lambda p: p.stat().st_size)


def main() -> None:
    parser = argparse.ArgumentParser(description="同步历史作图状态 txt 到 listing 统一表")
    parser.add_argument("--file", type=Path, default=None, help="UTF-8 tab 分隔 txt 文件路径")
    parser.add_argument("--execute", action="store_true", help="真正写入数据库；不加则仅 dry-run")
    parser.add_argument("--no-backup", action="store_true", help="执行时不创建备份表")
    args = parser.parse_args()

    file_path = args.file or _default_desktop_txt()
    rows, skipped = load_import_rows(file_path)
    engine = get_db_engine()
    summary = summarize_rows(rows, skipped)
    sync_result = sync_rows(engine, rows, execute=args.execute, backup=not args.no_backup)
    print(json.dumps({"file": str(file_path), "summary": summary, "sync": sync_result, "skipped_sample": skipped[:20]}, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
