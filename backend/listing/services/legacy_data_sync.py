"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from config import config
from listing.db import build_listing_db_url, get_db_engine, get_listing_db_config


@dataclass(frozen=True)
class TableSyncSpec:
    table: str
    key_columns: Tuple[str, ...]
    skip_update_columns: Tuple[str, ...] = ("id",)


TABLE_SPECS: Tuple[TableSyncSpec, ...] = (
    TableSyncSpec("fs_data", ("sku",)),
    TableSyncSpec("productList", ("id",)),
    TableSyncSpec("amz_shop_list", ("id",)),
    TableSyncSpec("sp_shop_auth", ("seller_id", "marketplace_id")),
    TableSyncSpec("fs_image_uploads", ("file_token",)),
    TableSyncSpec("listing", ("sid", "seller_sku")),
    TableSyncSpec("amazon_listing_records", ("seller_id", "marketplace_id", "sku")),
    TableSyncSpec("amazon_listing_submission_events", ("id",)),
    TableSyncSpec("ops_opening_records", ("report_date", "operator_name")),
    TableSyncSpec("user_ids", ("用户 ID",)),
)


def _legacy_db_config() -> Dict[str, Any]:
    return dict(config.get("business_db") or {})


def _legacy_engine() -> Engine:
    return create_engine(build_listing_db_url(_legacy_db_config()), pool_pre_ping=True)


def _safe_cfg(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {k: cfg.get(k) for k in ("host", "port", "database", "username")}


def _same_db(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return (
        str(a.get("host") or "").lower() == str(b.get("host") or "").lower()
        and str(a.get("port") or "") == str(b.get("port") or "")
        and str(a.get("database") or "").lower() == str(b.get("database") or "").lower()
    )


def _q(name: str) -> str:
    return f"`{str(name).replace('`', '``')}`"


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(
        text(
            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"
        ),
        {"table": table},
    ).scalar())


def _columns(conn, table: str) -> List[str]:
    rows = conn.execute(
        text(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table "
            "ORDER BY ORDINAL_POSITION"
        ),
        {"table": table},
    ).scalars().all()
    return [str(r) for r in rows]


def _row_count(conn, table: str) -> int:
    return int(conn.execute(text(f"SELECT COUNT(*) FROM {_q(table)}")).scalar() or 0)


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def _where_clause(keys: Sequence[str], prefix: str = "") -> str:
    return " AND ".join(f"{_q(k)} = :{prefix}{i}" for i, k in enumerate(keys))


def _key_params(row: Dict[str, Any], keys: Sequence[str], prefix: str = "") -> Optional[Dict[str, Any]]:
    params: Dict[str, Any] = {}
    for i, key in enumerate(keys):
        value = row.get(key)
        if _is_blank(value):
            return None
        params[f"{prefix}{i}"] = value
    return params


def _iter_source_rows(conn, table: str, columns: Sequence[str], *, row_limit: Optional[int]) -> Iterable[Dict[str, Any]]:
    limit_sql = " LIMIT :row_limit" if row_limit else ""
    params = {"row_limit": int(row_limit)} if row_limit else {}
    sql = text(f"SELECT {', '.join(_q(c) for c in columns)} FROM {_q(table)}{limit_sql}")
    for row in conn.execute(sql, params).mappings():
        yield dict(row)


def _insert_row(conn, table: str, columns: Sequence[str], row: Dict[str, Any]) -> None:
    params = {f"c{i}": row.get(col) for i, col in enumerate(columns)}
    sql = text(
        f"INSERT INTO {_q(table)} ({', '.join(_q(c) for c in columns)}) "
        f"VALUES ({', '.join(':' + k for k in params)})"
    )
    conn.execute(sql, params)


def _update_missing_fields(
    conn,
    table: str,
    keys: Sequence[str],
    row: Dict[str, Any],
    target_row: Dict[str, Any],
    columns: Sequence[str],
    skip_columns: Sequence[str],
) -> int:
    key_set = set(keys)
    skip_set = set(skip_columns)
    update_cols: List[str] = []
    params: Dict[str, Any] = {}

    for col in columns:
        if col in key_set or col in skip_set:
            continue
        source_value = row.get(col)
        if _is_blank(source_value):
            continue
        if _is_blank(target_row.get(col)):
            params[f"u{len(update_cols)}"] = source_value
            update_cols.append(col)

    if not update_cols:
        return 0

    key_params = _key_params(row, keys, "k")
    if not key_params:
        return 0
    params.update(key_params)
    sql = text(
        f"UPDATE {_q(table)} SET "
        + ", ".join(f"{_q(col)} = :u{i}" for i, col in enumerate(update_cols))
        + f" WHERE {_where_clause(keys, 'k')}"
    )
    conn.execute(sql, params)
    return len(update_cols)


def _sync_table(
    source_conn,
    target_conn,
    spec: TableSyncSpec,
    *,
    execute: bool,
    row_limit: Optional[int],
) -> Dict[str, Any]:
    table = spec.table
    if not _table_exists(source_conn, table):
        return {"table": table, "skipped": True, "reason": "source table missing"}
    if not _table_exists(target_conn, table):
        return {"table": table, "skipped": True, "reason": "target table missing"}

    source_columns = _columns(source_conn, table)
    target_columns = _columns(target_conn, table)
    common_columns = [c for c in target_columns if c in source_columns]
    missing_keys = [c for c in spec.key_columns if c not in common_columns]
    if missing_keys:
        return {
            "table": table,
            "skipped": True,
            "reason": f"missing key columns: {', '.join(missing_keys)}",
        }

    select_target = text(
        f"SELECT {', '.join(_q(c) for c in common_columns)} "
        f"FROM {_q(table)} WHERE {_where_clause(spec.key_columns, 'k')} LIMIT 1"
    )

    inserted = 0
    updated_rows = 0
    updated_fields = 0
    skipped_no_key = 0
    scanned = 0

    for source_row in _iter_source_rows(source_conn, table, common_columns, row_limit=row_limit):
        scanned += 1
        key_params = _key_params(source_row, spec.key_columns, "k")
        if not key_params:
            skipped_no_key += 1
            continue

        target_row = target_conn.execute(select_target, key_params).mappings().first()
        if not target_row:
            inserted += 1
            if execute:
                _insert_row(target_conn, table, common_columns, source_row)
            continue

        fill_count = 0
        target_dict = dict(target_row)
        for col in common_columns:
            if col in spec.key_columns or col in spec.skip_update_columns:
                continue
            if not _is_blank(source_row.get(col)) and _is_blank(target_dict.get(col)):
                fill_count += 1
        if fill_count:
            updated_rows += 1
            updated_fields += fill_count
            if execute:
                _update_missing_fields(
                    target_conn,
                    table,
                    spec.key_columns,
                    source_row,
                    target_dict,
                    common_columns,
                    spec.skip_update_columns,
                )

    return {
        "table": table,
        "sourceRows": _row_count(source_conn, table),
        "targetRows": _row_count(target_conn, table),
        "scannedRows": scanned,
        "insertedRows" if execute else "wouldInsertRows": inserted,
        "updatedRows" if execute else "wouldUpdateRows": updated_rows,
        "updatedFields" if execute else "wouldUpdateFields": updated_fields,
        "skippedNoKey": skipped_no_key,
        "keyColumns": list(spec.key_columns),
        "commonColumns": len(common_columns),
    }


def sync_legacy_to_listing_db(
    *,
    tables: Optional[Sequence[str]] = None,
    execute: bool = False,
    row_limit: Optional[int] = None,
) -> Dict[str, Any]:
    """把旧 business_db 的 Listing 相关表补到新 listing.database。

    execute=False 为 dry-run,只计算会插入/补字段的数量。
    """
    source_cfg = _legacy_db_config()
    target_cfg = get_listing_db_config()
    if not source_cfg:
        raise RuntimeError("business_db 未配置,无法定位旧库")
    if _same_db(source_cfg, target_cfg):
        raise RuntimeError("旧库 business_db 与新库 listing.database 指向同一地址,已拒绝同步")

    selected = {t for t in (tables or []) if t}
    specs = [s for s in TABLE_SPECS if not selected or s.table in selected]
    unknown = sorted(selected - {s.table for s in TABLE_SPECS})
    if unknown:
        raise RuntimeError(f"未知同步表: {', '.join(unknown)}")

    source_engine = _legacy_engine()
    target_engine = get_db_engine()
    results: List[Dict[str, Any]] = []

    with source_engine.connect() as source_conn:
        if execute:
            with target_engine.begin() as target_conn:
                for spec in specs:
                    results.append(
                        _sync_table(source_conn, target_conn, spec, execute=True, row_limit=row_limit)
                    )
        else:
            with target_engine.connect() as target_conn:
                for spec in specs:
                    results.append(
                        _sync_table(source_conn, target_conn, spec, execute=False, row_limit=row_limit)
                    )

    return {
        "ok": True,
        "mode": "execute" if execute else "dry-run",
        "source": _safe_cfg(source_cfg),
        "target": _safe_cfg(target_cfg),
        "tables": results,
    }
