from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine


API_PATH = "/erp/sc/routing/data/local_inventory/getPurchasePlans"
TABLE_PURCHASE_PLANS = "erp_purchase_plans"
TABLE_SYNC_STATE = "erp_purchase_plan_sync_state"

DEFAULT_PAGE_LENGTH = 500
DEFAULT_INCREMENTAL_OVERLAP_SECONDS = 60
DEFAULT_INITIAL_LOOKBACK_DAYS = 30
DEFAULT_PAGE_SLEEP_SECONDS = 1.1
DEFAULT_MAX_RETRIES = 3
DEFAULT_UPSERT_BATCH_SIZE = 1
STATE_KEY_INCREMENTAL = "purchase_plans_incremental"


@dataclass(frozen=True)
class PurchasePlanSyncOptions:
    initial_lookback_days: int = DEFAULT_INITIAL_LOOKBACK_DAYS
    overlap_seconds: int = DEFAULT_INCREMENTAL_OVERLAP_SECONDS
    page_length: int = DEFAULT_PAGE_LENGTH
    page_sleep_seconds: float = DEFAULT_PAGE_SLEEP_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    upsert_batch_size: int = DEFAULT_UPSERT_BATCH_SIZE


@dataclass(frozen=True)
class SyncWindow:
    search_field_time: str
    start: datetime
    end: datetime


PostFunc = Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else None, ensure_ascii=False, sort_keys=True, default=str)


def _clean_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _int_or_none(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text_value = _clean_str(value)
    if not text_value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text_value, fmt)
        except ValueError:
            continue
    return None


def _format_api_time(value: datetime, search_field_time: str) -> str:
    if search_field_time == "update_time":
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value.strftime("%Y-%m-%d")


def build_incremental_window(
    *,
    now: Optional[datetime] = None,
    last_success_end_time: Optional[datetime],
    options: Optional[PurchasePlanSyncOptions] = None,
) -> SyncWindow:
    options = options or PurchasePlanSyncOptions()
    end = now or datetime.now()
    if last_success_end_time is None:
        start = end - timedelta(days=max(1, int(options.initial_lookback_days)))
    else:
        start = last_success_end_time - timedelta(seconds=max(0, int(options.overlap_seconds)))
    return SyncWindow(search_field_time="update_time", start=start, end=end)


def build_recent_backfill_window(
    *,
    now: Optional[datetime] = None,
    lookback_days: int = 30,
    search_field_time: str = "creator_time",
) -> SyncWindow:
    """回扫窗口。默认按 `creator_time`(采购计划的创建时间维度叫 creator_time)。

    `search_field_time` 可传 `update_time` 再跑一轮 —— 两个维度堵的是**不同的洞**:

    - `creator_time`:领星那边改了数据却没动 `update_time` 时,按 update_time 永远查不到
    - `update_time`:**我们自己**断网期间被改的老计划单。增量漏了它,而它的 creator_time
      早已超出回扫窗口,按创建时间也够不着

    所以两轮都要跑,不是二选一。
    """
    end = now or datetime.now()
    start = end - timedelta(days=max(1, int(lookback_days)))
    return SyncWindow(search_field_time=search_field_time, start=start, end=end)


def post_purchase_plans(body: Dict[str, Any], timeout: float = 90.0) -> Optional[Dict[str, Any]]:
    """Call Lingxing OpenAPI with the existing project signature/token helper."""
    from mwkj2_api.ads_overview_router import _lingxing_openapi_post

    return _lingxing_openapi_post(API_PATH, body, timeout=timeout)


def _extract_items(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = payload.get("data")
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        items = data.get("items") or data.get("list") or data.get("rows") or []
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return []


def _payload_total(payload: Dict[str, Any]) -> int:
    total = payload.get("total")
    if total is None and isinstance(payload.get("data"), dict):
        total = payload["data"].get("total")
    return _int_or_none(total) or 0


def _post_with_retries(
    post_func: PostFunc,
    body: Dict[str, Any],
    *,
    max_retries: int,
) -> Dict[str, Any]:
    last_error: Optional[Exception] = None
    for attempt in range(1, max(1, int(max_retries)) + 1):
        try:
            payload = post_func(body)
            if not isinstance(payload, dict):
                raise RuntimeError("ERP purchase plan API returned empty payload")
            code = payload.get("code")
            if code not in (None, 0, "0"):
                raise RuntimeError(f"ERP purchase plan API code={code}: {payload.get('message') or payload.get('error_details')}")
            return payload
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt >= max(1, int(max_retries)):
                break
            time.sleep(min(2 * attempt, 8))
    raise RuntimeError(str(last_error or "ERP purchase plan API request failed"))


def fetch_purchase_plan_pages(
    post_func: PostFunc,
    *,
    search_field_time: str,
    start: datetime,
    end: datetime,
    page_length: int = DEFAULT_PAGE_LENGTH,
    page_sleep_seconds: float = DEFAULT_PAGE_SLEEP_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch all pages for a time window. Status is intentionally not filtered."""
    length = max(1, min(int(page_length or DEFAULT_PAGE_LENGTH), DEFAULT_PAGE_LENGTH))
    offset = 0
    rows: List[Dict[str, Any]] = []
    pages = 0
    total = 0

    while True:
        body = {
            "search_field_time": search_field_time,
            "start_date": _format_api_time(start, search_field_time),
            "end_date": _format_api_time(end, search_field_time),
            "offset": offset,
            "length": length,
        }
        payload = _post_with_retries(post_func, body, max_retries=max_retries)
        items = _extract_items(payload)
        total = _payload_total(payload)
        rows.extend(items)
        pages += 1

        scanned = offset + len(items)
        if len(items) < length or (total > 0 and scanned >= total):
            break
        offset += length
        if page_sleep_seconds > 0:
            time.sleep(page_sleep_seconds)

    return rows, {"pages": pages, "total": total, "fetched": len(rows)}


def normalize_purchase_plan_row(row: Dict[str, Any]) -> Dict[str, Any]:
    plan_sn = _clean_str(row.get("plan_sn"))
    if not plan_sn:
        raise ValueError("purchase plan row missing plan_sn")
    return {
        "plan_sn": plan_sn,
        "ppg_sn": _clean_str(row.get("ppg_sn")),
        "status": _int_or_none(row.get("status")),
        "status_text": _clean_str(row.get("status_text")),
        "creator_uid": _int_or_none(row.get("creator_uid")),
        "creator_real_name": _clean_str(row.get("creator_real_name")),
        "create_time": _parse_datetime(row.get("create_time")),
        "pic_url": _clean_str(row.get("pic_url")),
        "spu": _clean_str(row.get("spu")),
        "spu_name": _clean_str(row.get("spu_name")),
        "product_id": _int_or_none(row.get("product_id")),
        "product_name": _clean_str(row.get("product_name")),
        "sku": _clean_str(row.get("sku")),
        "fnsku": _clean_str(row.get("fnsku")),
        "msku_json": _json(row.get("msku")),
        "attribute_json": _json(row.get("attribute")),
        "sid": _int_or_none(row.get("sid")),
        "seller_name": _clean_str(row.get("seller_name")),
        "marketplace": _clean_str(row.get("marketplace")),
        "supplier_id_json": _json(row.get("supplier_id")),
        "supplier_name": _clean_str(row.get("supplier_name")),
        "wid": _int_or_none(row.get("wid")),
        "warehouse_name": _clean_str(row.get("warehouse_name")),
        "purchaser_id": _int_or_none(row.get("purchaser_id")),
        "purchaser_name": _clean_str(row.get("purchaser_name")),
        "cg_box_pcs": _int_or_none(row.get("cg_box_pcs")),
        "quantity_plan": _int_or_none(row.get("quantity_plan")),
        "expect_arrive_time": _parse_datetime(row.get("expect_arrive_time")),
        "cg_uid": _int_or_none(row.get("cg_uid")),
        "cg_opt_username": _clean_str(row.get("cg_opt_username")),
        "remark": _clean_str(row.get("remark")),
        "plan_remark": _clean_str(row.get("plan_remark")),
        "is_combo": _int_or_none(row.get("is_combo")),
        "is_aux": _int_or_none(row.get("is_aux")),
        "is_related_process_plan": _int_or_none(row.get("is_related_process_plan")),
        "perm_uid_json": _json(row.get("perm_uid")),
        "perm_username_json": _json(row.get("perm_username")),
        "file_json": _json(row.get("file")),
        "source_update_time": _parse_datetime(row.get("update_time")),
        "raw_json": _json(row),
    }


def ensure_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE_PURCHASE_PLANS} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              plan_sn VARCHAR(80) NOT NULL,
              ppg_sn VARCHAR(80) NULL,
              status INT NULL,
              status_text VARCHAR(80) NULL,
              creator_uid BIGINT NULL,
              creator_real_name VARCHAR(120) NULL,
              create_time DATETIME NULL,
              pic_url TEXT NULL,
              spu VARCHAR(120) NULL,
              spu_name VARCHAR(255) NULL,
              product_id BIGINT NULL,
              product_name VARCHAR(255) NULL,
              sku VARCHAR(160) NULL,
              fnsku VARCHAR(160) NULL,
              msku_json LONGTEXT NULL,
              attribute_json LONGTEXT NULL,
              sid BIGINT NULL,
              seller_name VARCHAR(255) NULL,
              marketplace VARCHAR(40) NULL,
              supplier_id_json LONGTEXT NULL,
              supplier_name VARCHAR(255) NULL,
              wid BIGINT NULL,
              warehouse_name VARCHAR(255) NULL,
              purchaser_id BIGINT NULL,
              purchaser_name VARCHAR(120) NULL,
              cg_box_pcs INT NULL,
              quantity_plan INT NULL,
              expect_arrive_time DATETIME NULL,
              cg_uid BIGINT NULL,
              cg_opt_username VARCHAR(120) NULL,
              remark TEXT NULL,
              plan_remark TEXT NULL,
              is_combo TINYINT NULL,
              is_aux TINYINT NULL,
              is_related_process_plan TINYINT NULL,
              perm_uid_json LONGTEXT NULL,
              perm_username_json LONGTEXT NULL,
              file_json LONGTEXT NULL,
              source_update_time DATETIME NULL,
              raw_json LONGTEXT NOT NULL,
              first_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              last_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_erp_purchase_plans_plan_sn (plan_sn),
              KEY idx_erp_purchase_plans_sku (sku),
              KEY idx_erp_purchase_plans_status (status),
              KEY idx_erp_purchase_plans_expect_arrive (expect_arrive_time),
              KEY idx_erp_purchase_plans_source_update (source_update_time)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """))
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE_SYNC_STATE} (
              sync_key VARCHAR(80) PRIMARY KEY,
              last_success_end_time DATETIME NULL,
              last_run_summary LONGTEXT NULL,
              updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """))


def get_last_success_end_time(engine: Engine, sync_key: str = STATE_KEY_INCREMENTAL) -> Optional[datetime]:
    ensure_schema(engine)
    with engine.connect() as conn:
        row = conn.execute(
            text(f"SELECT last_success_end_time FROM {TABLE_SYNC_STATE} WHERE sync_key = :sync_key"),
            {"sync_key": sync_key},
        ).mappings().first()
    if not row:
        return None
    return _parse_datetime(row.get("last_success_end_time"))


def save_sync_state(
    engine: Engine,
    *,
    sync_key: str,
    last_success_end_time: datetime,
    summary: Dict[str, Any],
) -> None:
    ensure_schema(engine)
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {TABLE_SYNC_STATE}
              (sync_key, last_success_end_time, last_run_summary)
            VALUES
              (:sync_key, :last_success_end_time, :last_run_summary)
            ON DUPLICATE KEY UPDATE
              last_success_end_time = VALUES(last_success_end_time),
              last_run_summary = VALUES(last_run_summary),
              updated_at = CURRENT_TIMESTAMP
        """), {
            "sync_key": sync_key,
            "last_success_end_time": last_success_end_time,
            "last_run_summary": _json(summary),
        })


_UPSERT_COLUMNS = [
    "plan_sn",
    "ppg_sn",
    "status",
    "status_text",
    "creator_uid",
    "creator_real_name",
    "create_time",
    "pic_url",
    "spu",
    "spu_name",
    "product_id",
    "product_name",
    "sku",
    "fnsku",
    "msku_json",
    "attribute_json",
    "sid",
    "seller_name",
    "marketplace",
    "supplier_id_json",
    "supplier_name",
    "wid",
    "warehouse_name",
    "purchaser_id",
    "purchaser_name",
    "cg_box_pcs",
    "quantity_plan",
    "expect_arrive_time",
    "cg_uid",
    "cg_opt_username",
    "remark",
    "plan_remark",
    "is_combo",
    "is_aux",
    "is_related_process_plan",
    "perm_uid_json",
    "perm_username_json",
    "file_json",
    "source_update_time",
    "raw_json",
]


def _count_existing_plan_sns(engine: Engine, plan_sns: List[str], *, chunk: int = 1000) -> int:
    """Pre-upsert count of how many plan_sns already exist, to split inserted vs updated in logs.

    Cheap (indexed COUNT on the unique key, a few chunked queries per run) compared to the
    HTTP paging that dominates a sync run. rowcount from ON DUPLICATE KEY UPDATE can't tell
    insert from a no-op match under CLIENT_FOUND_ROWS, so we count existence explicitly.
    """
    if not plan_sns:
        return 0
    stmt = text(f"SELECT COUNT(*) FROM {TABLE_PURCHASE_PLANS} WHERE plan_sn IN :sns").bindparams(
        bindparam("sns", expanding=True)
    )
    existing = 0
    with engine.connect() as conn:
        for start in range(0, len(plan_sns), chunk):
            batch = plan_sns[start:start + chunk]
            existing += int(conn.execute(stmt, {"sns": batch}).scalar() or 0)
    return existing


def upsert_purchase_plan_rows(
    engine: Engine,
    rows: List[Dict[str, Any]],
    *,
    batch_size: int = DEFAULT_UPSERT_BATCH_SIZE,
    initialize_schema: bool = True,
) -> Dict[str, Any]:
    if initialize_schema:
        ensure_schema(engine)
    normalized: List[Dict[str, Any]] = []
    skipped_missing_plan_sn = 0
    for row in rows:
        try:
            normalized.append(normalize_purchase_plan_row(row))
        except ValueError:
            skipped_missing_plan_sn += 1
    if not normalized:
        return {"upserted": 0, "inserted": 0, "updated": 0, "skipped_missing_plan_sn": skipped_missing_plan_sn}

    
    distinct_keys = list({r["plan_sn"] for r in normalized})
    already_present = _count_existing_plan_sns(engine, distinct_keys)
    inserted = max(0, len(distinct_keys) - already_present)
    updated = len(distinct_keys) - inserted

    cols = ", ".join(f"`{col}`" for col in _UPSERT_COLUMNS)
    placeholders = ", ".join(f":{col}" for col in _UPSERT_COLUMNS)
    updates = ", ".join(
        f"`{col}` = VALUES(`{col}`)"
        for col in _UPSERT_COLUMNS
        if col != "plan_sn"
    )
    sql = text(f"""
        INSERT INTO {TABLE_PURCHASE_PLANS} ({cols}, first_seen_at, last_seen_at, synced_at)
        VALUES ({placeholders}, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON DUPLICATE KEY UPDATE
          {updates},
          last_seen_at = CURRENT_TIMESTAMP,
          synced_at = CURRENT_TIMESTAMP
    """)
    safe_batch_size = max(1, int(batch_size or DEFAULT_UPSERT_BATCH_SIZE))
    for start in range(0, len(normalized), safe_batch_size):
        batch = normalized[start:start + safe_batch_size]
        with engine.begin() as conn:
            conn.execute(sql, batch)
    return {
        "upserted": len(normalized),
        "inserted": inserted,
        "updated": updated,
        "skipped_missing_plan_sn": skipped_missing_plan_sn,
    }


def sync_purchase_plans_window(
    engine: Engine,
    window: SyncWindow,
    *,
    post_func: PostFunc = post_purchase_plans,
    options: Optional[PurchasePlanSyncOptions] = None,
) -> Dict[str, Any]:
    options = options or PurchasePlanSyncOptions()
    rows, fetch_stats = fetch_purchase_plan_pages(
        post_func,
        search_field_time=window.search_field_time,
        start=window.start,
        end=window.end,
        page_length=options.page_length,
        page_sleep_seconds=options.page_sleep_seconds,
        max_retries=options.max_retries,
    )
    write_stats = upsert_purchase_plan_rows(engine, rows, batch_size=options.upsert_batch_size)
    return {
        "ok": True,
        "searchFieldTime": window.search_field_time,
        "start": _format_api_time(window.start, window.search_field_time),
        "end": _format_api_time(window.end, window.search_field_time),
        **fetch_stats,
        **write_stats,
    }
