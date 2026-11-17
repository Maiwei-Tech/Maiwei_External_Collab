"""Amazon FBA 入仓货件状态只读核验；按 seller + 货件号缓存。"""

from collections import OrderedDict
from datetime import date, datetime
from threading import Lock
import time
from typing import Any, Dict, Iterable


_CACHE: "OrderedDict[tuple[str, str], tuple[float, Dict[str, Any]]]" = OrderedDict()
_CACHE_TTL = 600.0
_CACHE_MAX = 256
_LOCK = Lock()
LEGACY_MISSING_FBA_RECEIVED_DAYS = 30

_STATUS_LABELS = {
    "WORKING": "计划处理中",
    "SHIPPED": "已发货",
    "IN_TRANSIT": "运输中",
    "DELIVERED": "已送达 Amazon",
    "CHECKED_IN": "已登记入仓",
    "RECEIVING": "接收中",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
    "DELETED": "已删除",
    "ERROR": "货件异常",
}

_STATUS_STAGES = {
    "WORKING": "amazon-working",
    "SHIPPED": "amazon-shipped",
    "IN_TRANSIT": "amazon-shipped",
    "DELIVERED": "amazon-receiving",
    "CHECKED_IN": "amazon-receiving",
    "RECEIVING": "amazon-receiving",
    "CLOSED": "amazon-closed",
    "CANCELLED": "amazon-canceled",
    "DELETED": "amazon-canceled",
    "ERROR": "amazon-error",
}


def _codes(values: Iterable[Any]) -> list[str]:
    return sorted(
        {
            str(value or "").strip().upper()
            for value in values
            if str(value or "").strip()
        }
    )


def _cache_get(seller_id: str, code: str):
    key = (seller_id, code)
    with _LOCK:
        value = _CACHE.get(key)
        if not value:
            return None
        if time.time() - value[0] >= _CACHE_TTL:
            del _CACHE[key]
            return None
        _CACHE.move_to_end(key)
        return dict(value[1])


def _cache_set(seller_id: str, code: str, value: Dict[str, Any]) -> None:
    key = (seller_id, code)
    with _LOCK:
        _CACHE[key] = (time.time(), dict(value))
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def status_label(status: Any) -> str:
    value = str(status or "").strip().upper()
    return _STATUS_LABELS.get(value, value or "Amazon 未返回状态")


def status_stage(status: Any) -> str:
    return _STATUS_STAGES.get(str(status or "").strip().upper(), "unknown")


def fetch_shipment_statuses(auth: Dict[str, Any], shipment_codes: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """用 v0 getShipments 按货件号批量读取；结果含未返回/不可用三态。"""
    codes = _codes(shipment_codes)
    if not codes:
        return {}
    seller_id = str(auth.get("seller_id") or "").strip()
    result: Dict[str, Dict[str, Any]] = {}
    missing = []
    for code in codes:
        cached = _cache_get(seller_id, code)
        if cached is None:
            missing.append(code)
        else:
            result[code] = cached
    if not missing:
        return result

    checked_at = datetime.now().isoformat(timespec="seconds")
    if not seller_id or not auth.get("refresh_token"):
        for code in missing:
            value = {
                "shipmentId": code,
                "status": None,
                "statusLabel": "Amazon 货件授权不可用",
                "stage": "unknown",
                "checkedAt": checked_at,
                "source": "amazon_sp_api",
                "available": False,
            }
            _cache_set(seller_id, code, value)
            result[code] = value
        return result

    try:
        from listing.services import sp_api_client as spa

        response = spa.sp_api_request(
            refresh_token=str(auth["refresh_token"]),
            marketplace_id=str(auth.get("marketplace_id") or ""),
            region=str(auth.get("region") or ""),
            path="/fba/inbound/v0/shipments",
            
            
            query={
                "QueryType": "SHIPMENT",
                "ShipmentIdList": ",".join(missing),
                "MarketplaceId": str(auth.get("marketplace_id") or ""),
            },
        )
        payload = response.get("payload") or response
        rows = payload.get("ShipmentData") or []
        by_code = {
            str(row.get("ShipmentId") or "").strip().upper(): row
            for row in rows
            if isinstance(row, dict) and row.get("ShipmentId")
        }
        for code in missing:
            row = by_code.get(code)
            status = str((row or {}).get("ShipmentStatus") or "").strip().upper() or None
            value = {
                "shipmentId": code,
                "status": status,
                "statusLabel": status_label(status) if row else "Amazon 未返回该货件",
                "stage": status_stage(status),
                "destination": (row or {}).get("DestinationFulfillmentCenterId"),
                "name": (row or {}).get("ShipmentName"),
                "checkedAt": checked_at,
                "source": "amazon_sp_api",
                "available": bool(row),
            }
            _cache_set(seller_id, code, value)
            result[code] = value
    except Exception:
        
        for code in missing:
            value = {
                "shipmentId": code,
                "status": None,
                "statusLabel": "Amazon 货件状态查询失败",
                "stage": "unknown",
                "checkedAt": checked_at,
                "source": "amazon_sp_api",
                "available": False,
            }
            _cache_set(seller_id, code, value)
            result[code] = value
    return result


def _shipment_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "").strip().replace("/", "-")[:10])
    except ValueError:
        return None


def summarize_shipments(
    shipments: list[Dict[str, Any]],
    *,
    approved_at: Any = None,
    delivery_date: Any = None,
    as_of_date: date | None = None,
) -> Dict[str, Any]:
    """汇总 Amazon 实况；没有货件号的旧单按明确的历史兼容规则展示。"""
    if not shipments:
        record_date = _shipment_date(approved_at) or _shipment_date(delivery_date)
        today = as_of_date or date.today()
        if (
            record_date is not None
            and record_date <= today
            and (today - record_date).days >= LEGACY_MISSING_FBA_RECEIVED_DAYS
        ):
            return {
                "progress_stage": "received_legacy",
                "progress_label": "已签收（历史单）",
                "progress_eta": None,
                "progress_date_basis": "legacy_missing_fba_policy",
                "progress_policy_note": (
                    f"审批或发货记录已满 {LEGACY_MISSING_FBA_RECEIVED_DAYS} 天，"
                    "旧记录可能未保存 FBA 货件号，按运营规则视为已签收；"
                    "此状态不是 Amazon 回传。"
                ),
            }
        return {
            "progress_stage": "unknown",
            "progress_label": "FBA 货件号未取得",
            "progress_eta": None,
            "progress_date_basis": "amazon_shipment",
        }
    if len(shipments) == 1:
        shipment = shipments[0]
        label = str(shipment.get("statusLabel") or "状态未取得")
        return {
            "progress_stage": shipment.get("stage") or "unknown",
            "progress_label": label if label.startswith("Amazon") else f"Amazon：{label}",
            "progress_eta": None,
            "progress_date_basis": "amazon_shipment",
        }
    labels: Dict[str, int] = {}
    for shipment in shipments:
        label = str(shipment.get("statusLabel") or "状态未取得")
        labels[label] = labels.get(label, 0) + 1
    summary = " · ".join(f"{label} {count}" for label, count in labels.items())
    return {
        "progress_stage": "amazon-mixed",
        "progress_label": f"Amazon 货件：{summary}",
        "progress_eta": None,
        "progress_date_basis": "amazon_shipment",
    }
