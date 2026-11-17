"""发货进度共享只读规则；时效估算、库存接收推断均不代表逐票签收回执。"""

from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional


SHIP_ETA_DAYS_EU = {"air": 15, "slow_truck": 35, "slow_sea": 60}
SHIP_ETA_DAYS_AU = {"air": 15, "slow_truck": 40, "slow_sea": 40}
ARRIVAL_CONFIRM_GRACE_DAYS = 7


def ship_mode_kind(transport_mode: str, transport_channel: str) -> str:
    text_all = f"{transport_mode or ''} {transport_channel or ''}"
    if any(value in text_all for value in ("海派", "海运")):
        return "slow_sea"
    if any(value in text_all for value in ("卡航", "铁路", "卡车")):
        return "slow_truck"
    return "air"


def ship_eta(shipped_on: Optional[date], kind: str, store: str) -> Optional[date]:
    if not shipped_on:
        return None
    table = SHIP_ETA_DAYS_AU if str(store or "").upper().endswith("-AU") else SHIP_ETA_DAYS_EU
    return shipped_on + timedelta(days=table.get(kind, 15))


def _shipping_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "").strip().replace("/", "-")[:10])
    except ValueError:
        return None


def _quantity(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _receipt_from_inventory(
    evidence: Optional[Dict[str, Any]], *, serial: str, fnsku: str,
    actual: int, dispatched_on: Optional[date], today: date,
) -> Optional[Dict[str, Any]]:
    """单票、同 FNSKU 的零库存→在途→全量可售证据，不按库存余额分摊多票。"""
    if not evidence or not serial or not fnsku or not dispatched_on:
        return None
    if (str(evidence.get("serial") or "").strip() != str(serial).strip()
            or str(evidence.get("fnsku") or "").strip().casefold() != str(fnsku).strip().casefold()):
        return None
    numeric_fields = (
        "shipping_count", "shipped_qty", "baseline_available", "transit_qty",
        "received_available", "received_inbound", "current_available", "current_inbound",
    )
    values = {}
    for field in numeric_fields:
        value = evidence.get(field)
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
            if number < 0 or not number.is_integer():
                return None
            values[field] = int(number)
        except (TypeError, ValueError, OverflowError):
            return None
    if (values["shipping_count"] != 1 or values["shipped_qty"] != actual
            or values["baseline_available"] != 0
            or values["transit_qty"] < actual
            or values["received_available"] < actual or values["received_inbound"] != 0
            or values["current_inbound"] != 0):
        return None
    dates = {field: _shipping_date(evidence.get(field)) for field in (
        "baseline_at", "transit_at", "received_at", "current_sync_at",
    )}
    if any(value is None for value in dates.values()):
        return None
    if not (dates["baseline_at"] <= dispatched_on <= dates["transit_at"]
            < dates["received_at"] <= dates["current_sync_at"] <= today):
        return None
    if (today - dates["current_sync_at"]).days > 2:
        return None
    return {
        "fnsku": str(fnsku).strip(),
        "available": values["current_available"],
        "shippedQty": actual,
        "observedAt": str(evidence["received_at"]),
        "inventoryAt": str(evidence["current_sync_at"]),
        "basis": (
            f"同店、本地 SKU 范围仅一票有效发货 {actual} 件；源 FNSKU 与当前商品一致。"
            f"库存记录由发货前可售 0，经过在途，曾达到全量可售 {values['received_available']} 件；当前可售 {values['current_available']} 件且入库在途清零。"
            "这是库存变化推断，不是逐票签收回执。"
        ),
    }


def classify_shipping_progress(
    *,
    status: Any,
    actual_qty: Any,
    plan_qty: Any,
    delivery_date: Any = None,
    approved_at: Any = None,
    transport_mode: str = "",
    transport_channel: str = "",
    shop: str = "",
    as_of_date: Optional[date] = None,
    serial_number: str = "",
    fnsku: str = "",
    receipt_evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """优先使用严格关联的单票库存变化推断；无证据时仍使用审批与时效。"""
    normalized_status = str(status or "").strip().upper()
    actual = _quantity(actual_qty)
    planned = _quantity(plan_qty)
    progress = {
        "stage": "unknown",
        "label": "运输进度待核实",
        "qty": actual if actual > 0 else planned,
        "eta": None,
        "date_basis": None,
    }
    if normalized_status == "CANCELED":
        return {**progress, "stage": "canceled", "label": "已取消"}
    if normalized_status == "REJECTED":
        return {**progress, "stage": "rejected", "label": "已驳回"}
    if progress["qty"] <= 0 or actual < 0:
        return progress
    if normalized_status == "PENDING":
        if actual > 0:
            return {**progress, "stage": "destocked", "label": "已下架待审批"}
        return {**progress, "stage": "planned", "label": "计划待处理"}
    if normalized_status != "APPROVED" or actual <= 0:
        return progress
    receipt = _receipt_from_inventory(
        receipt_evidence, serial=serial_number, fnsku=fnsku, actual=actual,
        dispatched_on=_shipping_date(approved_at) or _shipping_date(delivery_date),
        today=as_of_date or date.today(),
    )
    if receipt:
        return {**progress, "stage": "received_inferred", "label": "已全部接收（推断）",
                "date_basis": "inventory_evidence", "receipt": receipt}
    
    if not str(transport_mode or "").strip() and not str(transport_channel or "").strip():
        return progress

    start = _shipping_date(approved_at)
    basis = "approval_end_time"
    if start is None:
        start = _shipping_date(delivery_date)
        basis = "delivery_date"
    if start is None:
        return progress
    eta = ship_eta(start, ship_mode_kind(transport_mode, transport_channel), shop)
    progress.update({"eta": eta.isoformat(), "date_basis": basis})
    today = as_of_date or date.today()
    if eta > today:
        return {**progress, "stage": "transit", "label": "预计在途"}
    overdue_days = (today - eta).days
    if overdue_days > ARRIVAL_CONFIRM_GRACE_DAYS:
        return {
            **progress,
            "stage": "receipt_missing",
            "label": f"签收结果缺失（超预计日 {overdue_days} 天）",
            "overdue_days": overdue_days,
        }
    return {**progress, "stage": "arrival_due", "label": "到货待核实（已到预计日）"}
