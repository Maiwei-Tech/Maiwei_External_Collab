"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection, Engine


API_PATH = "/erp/sc/routing/data/local_inventory/purchaseOrderList"
TABLE_ORDERS = "erp_purchase_orders"
TABLE_ITEMS = "erp_purchase_order_items"
TABLE_LOGISTICS = "erp_purchase_order_logistics"
TABLE_SYNC_STATE = "erp_purchase_order_sync_state"

DEFAULT_PAGE_LENGTH = 500
DEFAULT_INCREMENTAL_OVERLAP_SECONDS = 60
DEFAULT_INITIAL_LOOKBACK_DAYS = 30
DEFAULT_PAGE_SLEEP_SECONDS = 1.1
DEFAULT_MAX_RETRIES = 3
DEFAULT_UPSERT_BATCH_SIZE = 1
STATE_KEY_INCREMENTAL = "purchase_orders_incremental"


@dataclass(frozen=True)
class PurchaseOrderSyncOptions:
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


def _decimal_or_none(value: Any) -> Optional[Decimal]:
    """金额字段接口以字符串返回("135.00"),按十进制解析避免浮点误差。"""
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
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
    options: Optional[PurchaseOrderSyncOptions] = None,
) -> SyncWindow:
    options = options or PurchaseOrderSyncOptions()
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
    search_field_time: str = "create_time",
) -> SyncWindow:
    """回扫窗口。默认按 `create_time`(采购单接口的创建时间维度叫 create_time,
    不是采购计划的 creator_time)。

    `search_field_time` 可传 `update_time` 再跑一轮 —— 两个维度堵的是**不同的洞**:

    - `create_time`:领星那边改了数据却没动 `update_time` 时,按 update_time 永远查不到,
      只能按创建时间整片重扫兜回来
    - `update_time`:**我们自己**断网(如领星 IP 白名单失效)期间被改的老单子。增量漏了它,
      而它的 create_time 早已超出回扫窗口,按创建时间也够不着

    所以两轮都要跑,不是二选一。
    """
    end = now or datetime.now()
    start = end - timedelta(days=max(1, int(lookback_days)))
    return SyncWindow(search_field_time=search_field_time, start=start, end=end)




LINGXING_EXPECTED_EGRESS = "192.0.2.1"


def lingxing_proxies() -> Optional[Dict[str, str]]:
    """See the collaboration README for environment and data scope."""
    proxy = os.getenv("LINGXING_SOCKS_PROXY", "").strip()
    if not proxy:
        return None
    return {"http": proxy, "https": proxy}


def post_purchase_orders(body: Dict[str, Any], timeout: float = 90.0) -> Optional[Dict[str, Any]]:
    """复用项目现有的领星签名 / token helper。"""
    from mwkj2_api.ads_overview_router import _lingxing_openapi_post

    return _lingxing_openapi_post(
        API_PATH, body, timeout=timeout, proxies=lingxing_proxies()
    )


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


def _post_with_retries(post_func: PostFunc, body: Dict[str, Any], *, max_retries: int) -> Dict[str, Any]:
    last_error: Optional[Exception] = None
    for attempt in range(1, max(1, int(max_retries)) + 1):
        try:
            payload = post_func(body)
            if not isinstance(payload, dict):
                raise RuntimeError("ERP purchase order API returned empty payload")
            code = payload.get("code")
            if code not in (None, 0, "0"):
                raise RuntimeError(
                    f"ERP purchase order API code={code}: {payload.get('message') or payload.get('error_details')}"
                )
            return payload
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt >= max(1, int(max_retries)):
                break
            time.sleep(min(2 * attempt, 8))
    raise RuntimeError(str(last_error or "ERP purchase order API request failed"))


def fetch_purchase_order_pages(
    post_func: PostFunc,
    *,
    search_field_time: str,
    start: datetime,
    end: datetime,
    page_length: int = DEFAULT_PAGE_LENGTH,
    page_sleep_seconds: float = DEFAULT_PAGE_SLEEP_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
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




_NESTED_KEYS = ("item_list", "logistics_info")


def normalize_order_row(row: Dict[str, Any]) -> Dict[str, Any]:
    order_sn = _clean_str(row.get("order_sn"))
    if not order_sn:
        raise ValueError("purchase order row missing order_sn")
    header_only = {k: v for k, v in row.items() if k not in _NESTED_KEYS}
    return {
        "order_sn": order_sn,
        "custom_order_sn": _clean_str(row.get("custom_order_sn")),
        "supplier_id": _int_or_none(row.get("supplier_id")),
        "supplier_name": _clean_str(row.get("supplier_name")),
        "opt_uid": _int_or_none(row.get("opt_uid")),
        "opt_realname": _clean_str(row.get("opt_realname")),
        "create_time": _parse_datetime(row.get("create_time")),
        "order_time": _parse_datetime(row.get("order_time")),
        "source_update_time": _parse_datetime(row.get("update_time")),
        "purchase_type": _int_or_none(row.get("purchase_type")),
        "purchase_type_text": _clean_str(row.get("purchase_type_text")),
        "purchase_currency": _clean_str(row.get("purchase_currency")),
        "purchase_rate": _decimal_or_none(row.get("purchase_rate")),
        "status": _int_or_none(row.get("status")),
        "status_text": _clean_str(row.get("status_text")),
        "status_shipped": _int_or_none(row.get("status_shipped")),
        "status_shipped_text": _clean_str(row.get("status_shipped_text")),
        "pay_status": _int_or_none(row.get("pay_status")),
        "pay_status_text": _clean_str(row.get("pay_status_text")),
        "sub_status": _int_or_none(row.get("sub_status")),
        "sub_status_text": _clean_str(row.get("sub_status_text")),
        "alibaba_order_sn": _clean_str(row.get("alibaba_order_sn")),
        "quantity_total": _int_or_none(row.get("quantity_total")),
        "quantity_entry": _int_or_none(row.get("quantity_entry")),
        "quantity_real": _int_or_none(row.get("quantity_real")),
        "quantity_receive": _int_or_none(row.get("quantity_receive")),
        "amount_total": _decimal_or_none(row.get("amount_total")),
        "total_price": _decimal_or_none(row.get("total_price")),
        "payment": _decimal_or_none(row.get("payment")),
        "shipping_price": _decimal_or_none(row.get("shipping_price")),
        "shipping_currency": _clean_str(row.get("shipping_currency")),
        "other_fee": _decimal_or_none(row.get("other_fee")),
        "other_currency": _clean_str(row.get("other_currency")),
        "fee_part_type": _int_or_none(row.get("fee_part_type")),
        "icon": _clean_str(row.get("icon")),
        "is_tax": _int_or_none(row.get("is_tax")),
        "qc_type": _int_or_none(row.get("qc_type")),
        "wid": _int_or_none(row.get("wid")),
        "ware_house_name": _clean_str(row.get("ware_house_name")),
        "ware_house_bak_name": _clean_str(row.get("ware_house_bak_name")),
        "purchaser_id": _int_or_none(row.get("purchaser_id")),
        "contact_person": _clean_str(row.get("contact_person")),
        "contact_number": _clean_str(row.get("contact_number")),
        "settlement_method": _int_or_none(row.get("settlement_method")),
        "settlement_description": _clean_str(row.get("settlement_description")),
        "payment_method": _int_or_none(row.get("payment_method")),
        "auditor_uid": _int_or_none(row.get("auditor_uid")),
        "auditor_realname": _clean_str(row.get("auditor_realname")),
        "auditor_time": _parse_datetime(row.get("auditor_time")),
        "last_uid": _int_or_none(row.get("last_uid")),
        "last_realname": _clean_str(row.get("last_realname")),
        "last_time": _parse_datetime(row.get("last_time")),
        "principal_uids_json": _json(row.get("principal_uids")),
        "audit_uids_json": _json(row.get("audit_uids")),
        "custom_fields_json": _json(row.get("custom_fields")),
        "remark": _clean_str(row.get("remark")),
        "reason": _clean_str(row.get("reason")),
        
        "raw_json": _json(header_only),
    }


def normalize_item_row(order_sn: str, row: Dict[str, Any]) -> Dict[str, Any]:
    item_id = _int_or_none(row.get("id"))
    if not item_id:
        raise ValueError("purchase order item missing id")
    source_is_delete = _int_or_none(row.get("is_delete")) or 0
    return {
        "order_sn": order_sn,
        "item_id": item_id,
        "plan_sn": _clean_str(row.get("plan_sn")),
        "relation_purchase_plan_json": _json(row.get("relation_purchase_plan")),
        "product_id": _int_or_none(row.get("product_id")),
        "product_name": _clean_str(row.get("product_name")),
        "sku": _clean_str(row.get("sku")),
        "fnsku": _clean_str(row.get("fnsku")),
        "sid": _clean_str(row.get("sid")),
        "model": _clean_str(row.get("model")),
        "spu": _clean_str(row.get("spu")),
        "spu_name": _clean_str(row.get("spu_name")),
        "wid": _int_or_none(row.get("wid")),
        "ware_house_name": _clean_str(row.get("ware_house_name")),
        "price": _decimal_or_none(row.get("price")),
        "amount": _decimal_or_none(row.get("amount")),
        "tax_rate": _decimal_or_none(row.get("tax_rate")),
        "quantity_plan": _int_or_none(row.get("quantity_plan")),
        "quantity_real": _int_or_none(row.get("quantity_real")),
        "quantity_entry": _int_or_none(row.get("quantity_entry")),
        "quantity_receive": _int_or_none(row.get("quantity_receive")),
        "quantity_return": _int_or_none(row.get("quantity_return")),
        "quantity_exchange": _int_or_none(row.get("quantity_exchange")),
        "quantity_qc": _int_or_none(row.get("quantity_qc")),
        "quantity_qc_prepare": _int_or_none(row.get("quantity_qc_prepare")),
        "quantity_per_case": _int_or_none(row.get("quantity_per_case")),
        "cases_num": _int_or_none(row.get("cases_num")),
        "expect_arrive_time": _parse_datetime(row.get("expect_arrive_time")),
        "remark": _clean_str(row.get("remark")),
        "msku_json": _json(row.get("msku")),
        "attribute_json": _json(row.get("attribute")),
        "custom_fields_json": _json(row.get("custom_fields")),
        "source_is_delete": source_is_delete,
        
        "is_deleted": 1 if source_is_delete else 0,
        "raw_json": _json(row),
    }


def normalize_logistics_row(order_sn: str, row: Dict[str, Any]) -> Dict[str, Any]:
    pol_id = _clean_str(row.get("pol_id"))
    if not pol_id:
        raise ValueError("purchase order logistics missing pol_id")
    return {
        "order_sn": order_sn,
        "pol_id": pol_id,
        "logistics_company": _clean_str(row.get("logistics_company")),
        "logistics_order_no": _clean_str(row.get("logistics_order_no")),
        "purchase_order_id": _clean_str(row.get("purchase_order_id")),
        "purchase_order_sn": _clean_str(row.get("purchase_order_sn")) or order_sn,
        "is_deleted": 0,
        "raw_json": _json(row),
    }


def split_order_payload(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """把接口返回的采购单列表拆成三组规整行 + 跳过计数。"""
    orders: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    logistics: List[Dict[str, Any]] = []
    skipped = {"orders_missing_order_sn": 0, "items_missing_id": 0, "logistics_missing_pol_id": 0}

    for row in rows:
        try:
            order = normalize_order_row(row)
        except ValueError:
            skipped["orders_missing_order_sn"] += 1
            continue
        orders.append(order)
        order_sn = order["order_sn"]
        for item in row.get("item_list") or []:
            if not isinstance(item, dict):
                continue
            try:
                items.append(normalize_item_row(order_sn, item))
            except ValueError:
                skipped["items_missing_id"] += 1
        for logi in row.get("logistics_info") or []:
            if not isinstance(logi, dict):
                continue
            try:
                logistics.append(normalize_logistics_row(order_sn, logi))
            except ValueError:
                skipped["logistics_missing_pol_id"] += 1

    return {"orders": orders, "items": items, "logistics": logistics, "skipped": skipped}




def ensure_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE_ORDERS} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              order_sn VARCHAR(80) NOT NULL,
              custom_order_sn VARCHAR(80) NULL,
              supplier_id BIGINT NULL,
              supplier_name VARCHAR(255) NULL,
              opt_uid BIGINT NULL,
              opt_realname VARCHAR(120) NULL,
              create_time DATETIME NULL,
              order_time DATETIME NULL,
              source_update_time DATETIME NULL,
              purchase_type INT NULL,
              purchase_type_text VARCHAR(60) NULL,
              purchase_currency VARCHAR(20) NULL,
              purchase_rate DECIMAL(18,6) NULL,
              status INT NULL,
              status_text VARCHAR(60) NULL,
              status_shipped INT NULL,
              status_shipped_text VARCHAR(60) NULL,
              pay_status INT NULL,
              pay_status_text VARCHAR(60) NULL,
              sub_status INT NULL,
              sub_status_text VARCHAR(60) NULL,
              alibaba_order_sn VARCHAR(80) NULL,
              quantity_total INT NULL,
              quantity_entry INT NULL,
              quantity_real INT NULL,
              quantity_receive INT NULL,
              amount_total DECIMAL(18,4) NULL,
              total_price DECIMAL(18,4) NULL,
              payment DECIMAL(18,4) NULL,
              shipping_price DECIMAL(18,4) NULL,
              shipping_currency VARCHAR(20) NULL,
              other_fee DECIMAL(18,4) NULL,
              other_currency VARCHAR(20) NULL,
              fee_part_type INT NULL,
              icon VARCHAR(20) NULL,
              is_tax TINYINT NULL,
              qc_type INT NULL,
              wid BIGINT NULL,
              ware_house_name VARCHAR(255) NULL,
              ware_house_bak_name VARCHAR(255) NULL,
              purchaser_id BIGINT NULL,
              contact_person VARCHAR(120) NULL,
              contact_number VARCHAR(120) NULL,
              settlement_method INT NULL,
              settlement_description VARCHAR(255) NULL,
              payment_method BIGINT NULL,
              auditor_uid BIGINT NULL,
              auditor_realname VARCHAR(120) NULL,
              auditor_time DATETIME NULL,
              last_uid BIGINT NULL,
              last_realname VARCHAR(120) NULL,
              last_time DATETIME NULL,
              principal_uids_json LONGTEXT NULL,
              audit_uids_json LONGTEXT NULL,
              custom_fields_json LONGTEXT NULL,
              remark TEXT NULL,
              reason TEXT NULL,
              raw_json LONGTEXT NOT NULL,
              first_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              last_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_erp_purchase_orders_order_sn (order_sn),
              KEY idx_erp_purchase_orders_status (status),
              KEY idx_erp_purchase_orders_status_shipped (status_shipped),
              KEY idx_erp_purchase_orders_create_time (create_time),
              KEY idx_erp_purchase_orders_source_update (source_update_time)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """))
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE_ITEMS} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              order_sn VARCHAR(80) NOT NULL,
              item_id BIGINT NOT NULL,
              plan_sn VARCHAR(80) NULL,
              relation_purchase_plan_json LONGTEXT NULL,
              product_id BIGINT NULL,
              product_name VARCHAR(255) NULL,
              sku VARCHAR(160) NULL,
              fnsku VARCHAR(160) NULL,
              sid VARCHAR(40) NULL,
              model VARCHAR(160) NULL,
              spu VARCHAR(120) NULL,
              spu_name VARCHAR(255) NULL,
              wid BIGINT NULL,
              ware_house_name VARCHAR(255) NULL,
              price DECIMAL(18,4) NULL,
              amount DECIMAL(18,4) NULL,
              tax_rate DECIMAL(10,4) NULL,
              quantity_plan INT NULL,
              quantity_real INT NULL,
              quantity_entry INT NULL,
              quantity_receive INT NULL,
              quantity_return INT NULL,
              quantity_exchange INT NULL,
              quantity_qc INT NULL,
              quantity_qc_prepare INT NULL,
              quantity_per_case INT NULL,
              cases_num INT NULL,
              expect_arrive_time DATETIME NULL,
              remark TEXT NULL,
              msku_json LONGTEXT NULL,
              attribute_json LONGTEXT NULL,
              custom_fields_json LONGTEXT NULL,
              source_is_delete TINYINT NOT NULL DEFAULT 0,
              is_deleted TINYINT NOT NULL DEFAULT 0,
              raw_json LONGTEXT NOT NULL,
              first_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              last_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_erp_purchase_order_items (order_sn, item_id),
              KEY idx_erp_purchase_order_items_item_id (item_id),
              KEY idx_erp_purchase_order_items_sku (sku),
              KEY idx_erp_purchase_order_items_plan_sn (plan_sn),
              KEY idx_erp_purchase_order_items_expect_arrive (expect_arrive_time)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
        """))
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE_LOGISTICS} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              order_sn VARCHAR(80) NOT NULL,
              pol_id VARCHAR(64) NOT NULL,
              logistics_company VARCHAR(160) NULL,
              logistics_order_no VARCHAR(160) NULL,
              purchase_order_id VARCHAR(120) NULL,
              purchase_order_sn VARCHAR(80) NULL,
              is_deleted TINYINT NOT NULL DEFAULT 0,
              raw_json LONGTEXT NOT NULL,
              first_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              last_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_erp_purchase_order_logistics (order_sn, pol_id),
              KEY idx_erp_purchase_order_logistics_no (logistics_order_no)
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




_ORDER_COLUMNS = [
    "order_sn", "custom_order_sn", "supplier_id", "supplier_name", "opt_uid", "opt_realname",
    "create_time", "order_time", "source_update_time", "purchase_type", "purchase_type_text",
    "purchase_currency", "purchase_rate", "status", "status_text", "status_shipped",
    "status_shipped_text", "pay_status", "pay_status_text", "sub_status", "sub_status_text",
    "alibaba_order_sn", "quantity_total", "quantity_entry", "quantity_real", "quantity_receive",
    "amount_total", "total_price", "payment", "shipping_price", "shipping_currency", "other_fee",
    "other_currency", "fee_part_type", "icon", "is_tax", "qc_type", "wid", "ware_house_name",
    "ware_house_bak_name", "purchaser_id", "contact_person", "contact_number", "settlement_method",
    "settlement_description", "payment_method", "auditor_uid", "auditor_realname", "auditor_time",
    "last_uid", "last_realname", "last_time", "principal_uids_json", "audit_uids_json",
    "custom_fields_json", "remark", "reason", "raw_json",
]

_ITEM_COLUMNS = [
    "order_sn", "item_id", "plan_sn", "relation_purchase_plan_json", "product_id", "product_name",
    "sku", "fnsku", "sid", "model", "spu", "spu_name", "wid", "ware_house_name", "price", "amount",
    "tax_rate", "quantity_plan", "quantity_real", "quantity_entry", "quantity_receive",
    "quantity_return", "quantity_exchange", "quantity_qc", "quantity_qc_prepare",
    "quantity_per_case", "cases_num", "expect_arrive_time", "remark", "msku_json", "attribute_json",
    "custom_fields_json", "source_is_delete", "is_deleted", "raw_json",
]

_LOGISTICS_COLUMNS = [
    "order_sn", "pol_id", "logistics_company", "logistics_order_no", "purchase_order_id",
    "purchase_order_sn", "is_deleted", "raw_json",
]


def _upsert_sql(table: str, columns: Sequence[str], key_columns: Sequence[str]) -> Any:
    cols = ", ".join(f"`{col}`" for col in columns)
    placeholders = ", ".join(f":{col}" for col in columns)
    updates = ", ".join(f"`{col}` = VALUES(`{col}`)" for col in columns if col not in key_columns)
    return text(f"""
        INSERT INTO {table} ({cols}, first_seen_at, last_seen_at, synced_at)
        VALUES ({placeholders}, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON DUPLICATE KEY UPDATE
          {updates},
          last_seen_at = CURRENT_TIMESTAMP,
          synced_at = CURRENT_TIMESTAMP
    """)


def _executemany(conn: Connection, sql: Any, rows: Sequence[Dict[str, Any]], batch_size: int) -> None:
    size = max(1, int(batch_size or DEFAULT_UPSERT_BATCH_SIZE))
    for start in range(0, len(rows), size):
        conn.execute(sql, list(rows[start:start + size]))


def _mark_missing(conn: Connection, table: str, order_sns: Sequence[str], run_started_at: datetime, *, chunk: int = 500) -> int:
    """把本轮碰过的采购单下、这次没再返回的行标记 is_deleted=1。

    判据是 `last_seen_at < run_started_at`,两端都取**库时钟**(run_started_at 由
    `SELECT CURRENT_TIMESTAMP` 取得),所以不受应用机时钟偏差影响。
    """
    if not order_sns:
        return 0
    stmt = text(f"""
        UPDATE {table} SET is_deleted = 1
        WHERE order_sn IN :sns AND last_seen_at < :run_started_at AND is_deleted = 0
    """).bindparams(bindparam("sns", expanding=True))
    affected = 0
    for start in range(0, len(order_sns), chunk):
        result = conn.execute(stmt, {
            "sns": list(order_sns[start:start + chunk]),
            "run_started_at": run_started_at,
        })
        affected += int(result.rowcount or 0)
    return affected


def _count_existing(conn: Connection, table: str, order_sns: Sequence[str], *, chunk: int = 1000) -> int:
    """upsert 前先数已存在的采购单数,用来把日志里的新增 / 更新分开。

    `ON DUPLICATE KEY UPDATE` 的 rowcount 在 CLIENT_FOUND_ROWS 下分不出插入和空更新,
    所以显式数一次(唯一键上的 COUNT,相对整轮 HTTP 翻页可忽略)。
    """
    if not order_sns:
        return 0
    stmt = text(f"SELECT COUNT(*) FROM {table} WHERE order_sn IN :sns").bindparams(
        bindparam("sns", expanding=True)
    )
    existing = 0
    for start in range(0, len(order_sns), chunk):
        existing += int(conn.execute(stmt, {"sns": list(order_sns[start:start + chunk])}).scalar() or 0)
    return existing


def upsert_purchase_orders(
    engine: Engine,
    payload_rows: Sequence[Dict[str, Any]],
    *,
    batch_size: int = DEFAULT_UPSERT_BATCH_SIZE,
    initialize_schema: bool = True,
) -> Dict[str, Any]:
    """三表幂等写入 + 消失行标记。整体一个事务:要么整轮生效,要么不留半拉状态。"""
    if initialize_schema:
        ensure_schema(engine)
    split = split_order_payload(payload_rows)
    orders, items, logistics = split["orders"], split["items"], split["logistics"]
    if not orders:
        return {
            "orders": 0, "orders_inserted": 0, "orders_updated": 0,
            "items": 0, "logistics": 0,
            "items_marked_deleted": 0, "logistics_marked_deleted": 0,
            "skipped": split["skipped"],
        }

    order_sns = list({row["order_sn"] for row in orders})
    with engine.begin() as conn:
        run_started_at = conn.execute(text("SELECT CURRENT_TIMESTAMP")).scalar()
        already_present = _count_existing(conn, TABLE_ORDERS, order_sns)

        _executemany(conn, _upsert_sql(TABLE_ORDERS, _ORDER_COLUMNS, ["order_sn"]), orders, batch_size)
        _executemany(conn, _upsert_sql(TABLE_ITEMS, _ITEM_COLUMNS, ["order_sn", "item_id"]), items, batch_size)
        _executemany(
            conn, _upsert_sql(TABLE_LOGISTICS, _LOGISTICS_COLUMNS, ["order_sn", "pol_id"]),
            logistics, batch_size,
        )

        items_marked = _mark_missing(conn, TABLE_ITEMS, order_sns, run_started_at)
        logistics_marked = _mark_missing(conn, TABLE_LOGISTICS, order_sns, run_started_at)

    inserted = max(0, len(order_sns) - already_present)
    return {
        "orders": len(orders),
        "orders_inserted": inserted,
        "orders_updated": len(order_sns) - inserted,
        "items": len(items),
        "logistics": len(logistics),
        "items_marked_deleted": items_marked,
        "logistics_marked_deleted": logistics_marked,
        "skipped": split["skipped"],
    }


def sync_purchase_orders_window(
    engine: Engine,
    window: SyncWindow,
    *,
    post_func: PostFunc = post_purchase_orders,
    options: Optional[PurchaseOrderSyncOptions] = None,
) -> Dict[str, Any]:
    options = options or PurchaseOrderSyncOptions()
    rows, fetch_stats = fetch_purchase_order_pages(
        post_func,
        search_field_time=window.search_field_time,
        start=window.start,
        end=window.end,
        page_length=options.page_length,
        page_sleep_seconds=options.page_sleep_seconds,
        max_retries=options.max_retries,
    )
    write_stats = upsert_purchase_orders(engine, rows, batch_size=options.upsert_batch_size)
    return {
        "ok": True,
        "searchFieldTime": window.search_field_time,
        "start": _format_api_time(window.start, window.search_field_time),
        "end": _format_api_time(window.end, window.search_field_time),
        **fetch_stats,
        **write_stats,
    }
