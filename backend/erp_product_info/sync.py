"""Bounded product-detail batches; no DDL and no transaction during HTTP."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sys
from time import sleep

from sqlalchemy import insert, inspect, select, text, update

from .payload import ProductPayloadError, _integer, _sku, normalize_product
from .schema import products, states
from .settings import ProductInfoSettingsError, SyncOptions


API_PATH = "/erp/sc/routing/data/local_inventory/batchGetProductInfo"
LOCK_NAME = "portal:erp_product_info"
STATE_KEY = "product_info_refresh"

MAX_RECOVERY_REQUESTS = 256
RECOVERY_WAIT_SECONDS = 2
ERROR_CODES = {"invalid_product_payload", "invalid_source_catalog", "invalid_settings",
               "source_unavailable", "schema_not_ready", "schema_check_failed",
               "product_api_failed", "database_write_failed",
               "sync_lock_failed", "sync_lock_lost", "sync_failed"}


class ProductInfoSyncError(RuntimeError):
    """Only a fixed safe code reaches the scheduler's persisted run log."""
    def __init__(self, code="sync_failed", counts=None):
        self.code = code if code in ERROR_CODES else "sync_failed"
        self.counts = dict(counts or {})
        message = "领星产品配方同步失败（%s），请查看同步状态或联系数字化部。" % self.code
        if self.code == "schema_not_ready":
            message = "领星产品配方同步未执行（schema_not_ready）：目标业务库缺少配方表或状态表，请核对部署迁移与数据库配置。"
        if counts:
            message += "已写入 %s 个 SKU，成功 %s 批、失败 %s 批。" % (
                counts["synced"], counts["batches"], counts["failed_batches"])
        super().__init__(message)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@contextmanager
def sync_lock(engine):
    """A MySQL session lock covers both scheduled and manually triggered runs."""
    if engine.dialect.name != "mysql":
        raise ProductInfoSyncError("sync_lock_failed")
    with engine.connect() as conn:
        acquired = False
        try:
            try:
                value = conn.scalar(text("SELECT GET_LOCK(:name, 0)"), {"name": LOCK_NAME})
            except Exception:
                conn.invalidate()
                raise ProductInfoSyncError("sync_lock_failed") from None
            acquired = value == 1
            conn.commit()
            if value not in (0, 1):
                raise ProductInfoSyncError("sync_lock_failed")
            yield conn if acquired else None
        finally:
            if acquired:
                body_failed = sys.exc_info()[0] is not None
                try:
                    if conn.in_transaction():
                        conn.rollback()
                    released = conn.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": LOCK_NAME})
                    conn.commit()
                    if released != 1:
                        raise ProductInfoSyncError("sync_lock_failed")
                except Exception:
                    
                    conn.invalidate()
                    if not body_failed:
                        raise ProductInfoSyncError("sync_lock_failed") from None


@contextmanager
def transaction(conn):
    with conn.begin():
        if conn.dialect.name == "mysql":
            owned = conn.scalar(text("SELECT IS_USED_LOCK(:name) = CONNECTION_ID()"),
                                {"name": LOCK_NAME})
            if owned != 1:
                raise ProductInfoSyncError("sync_lock_lost")
        yield


def load_candidates(conn, max_candidates=100000):
    """Refresh current combos and existing mirrors, including newly ordinary SKUs."""
    statement = text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ p.sku, p.id AS source_product_row_id,
               p.update_time AS source_product_update_time, p.is_combo
        FROM productList p
        JOIN (SELECT sku, MAX(id) AS id FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> '' GROUP BY sku) latest ON latest.id = p.id
        LEFT JOIN erp_product_info mirror ON mirror.sku = p.sku
        WHERE p.is_combo = '1' OR mirror.sku IS NOT NULL
        ORDER BY p.id
        LIMIT :limit
    """)
    with transaction(conn):
        rows = conn.execute(statement, {"limit": max_candidates + 1}).mappings().all()
    if len(rows) > max_candidates:
        raise ProductInfoSyncError("invalid_source_catalog")
    result, seen = [], set()
    try:
        for row in rows:
            sku = _sku(row["sku"])
            if sku in seen or _integer(row["is_combo"]) not in (0, 1):
                raise ProductPayloadError("invalid_source_catalog")
            seen.add(sku)
            source_time = _integer(row["source_product_update_time"], optional=True)
            if source_time is not None and source_time < 0:
                raise ProductPayloadError("invalid_source_catalog")
            result.append({"sku": sku,
                           "source_product_row_id": _integer(row["source_product_row_id"], positive=True),
                           "source_product_update_time": source_time})
    except ProductPayloadError:
        raise ProductInfoSyncError("invalid_source_catalog") from None
    return result


def normalize_batch(payload, candidates, synced_at):
    if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
        raise ProductInfoSyncError("product_api_failed")
    returned = payload.get("data")
    if not isinstance(returned, list):
        raise ProductInfoSyncError("invalid_product_payload")
    wanted = {row["sku"]: row for row in candidates}
    by_sku = {}
    for product in returned:
        if not isinstance(product, dict):
            raise ProductPayloadError("invalid_product_response")
        sku = _sku(product.get("sku"))
        if product.get("sku") != sku or sku not in wanted or sku in by_sku:
            raise ProductPayloadError("unexpected_or_duplicate_product")
        normalized = normalize_product(product, sku)
        
        try:
            json.dumps(product, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise ProductPayloadError("invalid_raw_json") from None
        by_sku[sku] = {"sku": sku, "product_id": normalized["id"],
                       "is_combo": bool(normalized["is_combo"]),
                       "combo_product_list": normalized["combo_product_list"],
                       "raw_json": product, "synced_at": synced_at,
                       **{key: value for key, value in wanted[sku].items() if key != "sku"}}
    if set(by_sku) != set(wanted):
        raise ProductPayloadError("missing_product")
    return [by_sku[row["sku"]] for row in candidates]


def _upsert_products(conn, rows):
    if conn.dialect.name == "mysql":
        from sqlalchemy.dialects.mysql import insert as dialect_insert

        statement = dialect_insert(products).values(rows)
        statement = statement.on_duplicate_key_update(
            **{column.name: statement.inserted[column.name] for column in products.c
               if column.name != "sku"})
    elif conn.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert

        statement = dialect_insert(products).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[products.c.sku],
            set_={column.name: statement.excluded[column.name] for column in products.c
                  if column.name != "sku"})
    else:
        raise ProductInfoSyncError("database_write_failed")
    conn.execute(statement)


def _state_values(started_at, now, status, counts, last_success_at, error_code=None):
    return {"sync_key": STATE_KEY, "last_started_at": started_at,
            "last_success_at": last_success_at, "status": status,
            "candidate_count": counts["candidates"], "synced_count": counts["synced"],
            "batch_count": counts["batches"], "failed_batch_count": counts["failed_batches"],
            "error_code": error_code, "updated_at": now}


def _save_state(conn, values):
    exists = conn.scalar(select(states.c.sync_key).where(states.c.sync_key == STATE_KEY))
    if exists is None:
        conn.execute(insert(states).values(**values))
    else:
        
        changes = values if values["status"] == "success" else {
            key: value for key, value in values.items() if key != "last_success_at"}
        conn.execute(update(states).where(states.c.sync_key == STATE_KEY).values(**changes))


def _failure_code(error, stage):
    if isinstance(error, ProductInfoSyncError):
        return error.code
    if isinstance(error, ProductPayloadError):
        return "invalid_product_payload"
    if isinstance(error, ProductInfoSettingsError):
        return "invalid_settings"
    if stage == "schema_check":
        return "schema_check_failed"
    if stage == "source_read":
        return "source_unavailable"
    if stage in {"client_create", "product_api"}:
        return "product_api_failed"
    if stage in {"state_write", "batch_write"}:
        return "database_write_failed"
    return "sync_failed"


def sync_product_info(conn, *, client_factory, options=None, now=utcnow):
    """Run under sync_lock; committed good batches survive a later failed batch."""
    options = options or SyncOptions()
    if (type(options.batch_size) is not int or not 1 <= options.batch_size <= 100
            or type(options.max_candidates) is not int or not 1 <= options.max_candidates <= 100000):
        raise ProductInfoSyncError("invalid_settings")
    started_at, last_success_at = now(), None
    counts = {"candidates": 0, "synced": 0, "batches": 0, "failed_batches": 0,
              "failed_skus": 0, "recovery_requests": 0}
    stage, client = "schema_check", None
    try:
        
        with transaction(conn):
            inspector = inspect(conn)
            if not all(inspector.has_table(table.name) for table in (products, states)):
                raise ProductInfoSyncError("schema_not_ready")
        stage = "source_read"
        with transaction(conn):
            last_success_at = conn.scalar(select(states.c.last_success_at).where(states.c.sync_key == STATE_KEY))
        stage = "state_write"
        with transaction(conn):
            _save_state(conn, _state_values(started_at, now(), "running", counts, last_success_at))
        stage = "source_read"
        candidates = load_candidates(conn, options.max_candidates)
        counts["candidates"] = len(candidates)
        stage = "state_write"
        with transaction(conn):
            _save_state(conn, _state_values(started_at, now(), "running", counts, last_success_at))
        if candidates:
            stage = "client_create"
            client = client_factory()
        for start in range(0, len(candidates), options.batch_size):
            pending = [(candidates[start:start + options.batch_size], False, False)]
            while pending:
                batch, recovery, retried = pending.pop()
                rows = None
                if not recovery or counts["recovery_requests"] < MAX_RECOVERY_REQUESTS:
                    if recovery:
                        counts["recovery_requests"] += 1
                        if retried:
                            sleep(RECOVERY_WAIT_SECONDS)
                    stage = "product_api"
                    payload = client.call(API_PATH, skus=[row["sku"] for row in batch])
                    stage = "batch_validate"
                    try:
                        rows = normalize_batch(payload, batch, now())
                    except ProductPayloadError:
                        
                        
                        if not recovery or (len(batch) == 1 and not retried):
                            pending.append((batch, True, True))
                            continue
                        if len(batch) > 1:
                            middle = len(batch) // 2
                            pending.append((batch[middle:], True, False))
                            pending.append((batch[:middle], True, False))
                            continue
                if rows is None:
                    counts["failed_batches"] += 1
                    counts["failed_skus"] += len(batch)
                    stage = "state_write"
                    with transaction(conn):
                        _save_state(conn, _state_values(started_at, now(), "running", counts,
                                                       last_success_at, "invalid_product_payload"))
                    continue
                next_counts = dict(counts, synced=counts["synced"] + len(rows), batches=counts["batches"] + 1)
                stage = "batch_write"
                with transaction(conn):
                    _upsert_products(conn, rows)
                    _save_state(conn, _state_values(started_at, now(), "running", next_counts, last_success_at))
                counts = next_counts
        stage = "state_write"
        completed_at = now()
        status = "failed" if counts["failed_batches"] else "success"
        error_code = "invalid_product_payload" if counts["failed_batches"] else None
        completed_success = last_success_at if counts["failed_batches"] else completed_at
        with transaction(conn):
            _save_state(conn, _state_values(started_at, completed_at, status, counts,
                                           completed_success, error_code))
        return {"status": status, **counts, "failed": counts["failed_batches"], "error_code": error_code,
                "last_success_at": completed_success.isoformat() if completed_success else None,
                "summary": "产品配方同步：已写入 %s 个 SKU，成功 %s 批、未完成 %s 批（%s 个 SKU），补查 %s 次" % (
                    counts["synced"], counts["batches"], counts["failed_batches"],
                    counts["failed_skus"], counts["recovery_requests"])}
    except Exception as error:
        code = _failure_code(error, stage)
        if conn.in_transaction():
            conn.rollback()
        if stage != "schema_check":
            try:
                with transaction(conn):
                    _save_state(conn, _state_values(started_at, now(), "failed", counts, last_success_at, code))
            except Exception:
                
                pass
        raise ProductInfoSyncError(code, counts) from None
    finally:
        if client is not None:
            body_failed = sys.exc_info()[0] is not None
            try:
                client.close()
            except Exception:
                if not body_failed:
                    raise ProductInfoSyncError("product_api_failed") from None
