"""Read formal shipment evidence without inferring dispatch or arrival facts.

Task timestamps use the millisecond contract in purchase_warehouse.bi.timing.
The caller authorizes the destination; this adapter additionally checks its exact
SID/shop identity. It does not read external logistics services or write data.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, inspect, text


SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_SKUS = 500
MAX_ROWS = 5000
_LATE_NODES = {"提交发票附件", "仓库物流审批"}
_REQUIRED = {
    "sku_details": {"id", "serial_number", "delivery_store", "sku_code"},
    "shipping_process": {"serial_number", "status", "start_time"},
    "amz_shop_list": {"sid", "Shop_Name"},
}
_OPTIONAL = {
    "sku_details": {"plan_quantity", "actual_quantity", "msku", "fnsku", "transport_channel"},
    "shipping_process": {"end_time", "current_node", "raw_data", "instance_code", "transport_mode"},
    "amz_fba_info": {"instance_code", "store_name", "fba_code"},
}


def _integer(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number < 0 or number != number.to_integral_value():
            return None
        return int(number)
    except (ValueError, InvalidOperation):
        return None


def _datetime(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time.min)
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return result.replace(tzinfo=SHANGHAI) if result.tzinfo is None else result.astimezone(SHANGHAI)


def _as_of(value):
    if value is None:
        return datetime.now(SHANGHAI)
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, time.max, SHANGHAI)
    result = _datetime(value)
    if result is None:
        raise ValueError("as_of must be a valid date or datetime")
    return result


def _tasks(raw):
    try:
        payload = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(payload, list):
            return payload
        data = payload.get("data") if isinstance(payload, dict) else None
        tasks = data.get("task_list") if isinstance(data, dict) else None
    except (TypeError, ValueError):
        return None
    return tasks if isinstance(tasks, list) else None


def _task_end(task, created_at, as_of):
    milliseconds = _integer(task.get("end_time"))
    if milliseconds is None:
        return None
    try:
        ended = datetime.fromtimestamp(milliseconds / 1000, timezone.utc).astimezone(SHANGHAI)
    except (ValueError, OverflowError, OSError):
        return None
    started = _integer(task.get("start_time"))
    if task.get("start_time") is not None and (started is None or milliseconds < started):
        return None
    if ended > as_of or (created_at is not None and ended < created_at):
        return None
    return ended


def _air_only(*values):
    modes = set()
    for value in values:
        label = str(value or "").strip()
        if any(word in label for word in ("停发", "停运", "暂停")):
            return False
        if any(word in label for word in ("空派", "空运")):
            modes.add("air")
        if any(word in label for word in ("海派", "海运")):
            modes.add("sea")
        if any(word in label for word in ("卡航", "卡车", "铁路")):
            modes.add("truck")
    return modes == {"air"}


def normalize_formal_plan(raw, *, shipment_ids=(), as_of=None):
    """Normalize one stable sku_details line; quantities remain independent.

    Approval completion is not dispatch. The DEMO-A6E4-UK air ETA is explicitly the
    operator's pack-date + 12-day estimate, never an actual arrival event.
    """
    line_id = _integer(raw.get("source_line_id", raw.get("id")))
    if line_id is None or line_id == 0:
        raise ValueError("Formal plan evidence requires a positive sku_details.id")
    observed_at = _as_of(as_of)
    created_at = _datetime(raw.get("created_at", raw.get("start_time")))
    completed_at = _datetime(raw.get("completed_at", raw.get("end_time")))
    notes = []
    if created_at is None or created_at > observed_at:
        created_at = None
        notes.append("流程发起时间无效，无法核对任务日期")
    if completed_at is not None and (completed_at > observed_at or (created_at and completed_at < created_at)):
        completed_at = None
        notes.append("流程结束时间无效，待核对")
    status = str(raw.get("approval_status", raw.get("status")) or "").strip().upper()
    node = str(raw.get("current_node") or "").strip()
    tasks = _tasks(raw.get("warehouse_tasks")) if "warehouse_tasks" in raw else _tasks(raw.get("raw_data"))
    approved = [task for task in tasks or [] if isinstance(task, dict)
                and str(task.get("status") or "").strip().upper() == "APPROVED"]
    picking_approved = any(str(task.get("node_name") or "").strip() == "仓库配货审批" for task in approved)
    current_pack_evidence = created_at is not None and (status == "APPROVED" or (
        status == "PENDING" and node in _LATE_NODES and picking_approved))
    packing = [_task_end(task, created_at, observed_at) for task in approved
               if str(task.get("node_name") or "").strip() == "仓库打包审批"]
    valid_packing = [ended for ended in packing if ended is not None]
    packed_at = max(valid_packing) if current_pack_evidence and valid_packing else None
    if tasks is None:
        notes.append("缺少可核对的仓库任务记录")
    elif packed_at is None:
        notes.append("未取得当前流程已完成打包及有效时间的证据")
    plan_qty = _integer(raw.get("plan_qty", raw.get("plan_quantity")))
    actual_qty = _integer(raw.get("actual_qty", raw.get("actual_quantity")))
    if plan_qty is None:
        notes.append("计划数量待核对")
    if actual_qty is None:
        notes.append("实际处理数量待核对")
    shop = str(raw.get("shop", raw.get("delivery_store")) or "").strip()
    eta = None
    eta_basis = None
    if shop == "DEMO-A6E4-UK" and packed_at and _air_only(raw.get("transport_mode"), raw.get("transport_channel")):
        eta = (packed_at.date() + timedelta(days=12)).isoformat()
        eta_basis = {"source": "operator_estimate", "base": "packed_at", "days": 12,
                     "label": "运营估算：A109-UK空派按打包完成日期+12天；不是实际到货"}
    if status in {"CANCELED", "CANCELLED", "REJECTED", "DELETED"}:
        stage = "canceled" if status != "REJECTED" else "rejected"
    elif packed_at:
        stage = "packed"
    elif status == "APPROVED":
        stage = "approved"
    elif status == "PENDING":
        stage = "planned"
    else:
        stage = "unknown"
    notes.append("审批结束不代表已交运；当前无可靠关联的交运及实际到货日期")
    codes = sorted({str(value).strip() for value in shipment_ids if value is not None and str(value).strip()})
    if codes:
        notes.append("FBA货件号按审批实例和店铺关联，未证明各货件内的SKU数量")
    return {
        "source_line_id": str(line_id),
        "serial_number": str(raw.get("serial_number") or "").strip(),
        "shop": shop,
        "sku": str(raw.get("sku", raw.get("sku_code")) or "").strip(),
        "source_msku": raw.get("source_msku", raw.get("msku")),
        "source_fnsku": raw.get("source_fnsku", raw.get("fnsku")),
        "transport_mode": raw.get("transport_mode"),
        "transport_channel": raw.get("transport_channel"),
        "plan_qty": plan_qty,
        "actual_qty": actual_qty,
        "approval_status": status,
        "current_node": node,
        "created_at": created_at.isoformat() if created_at else None,
        "packed_at": packed_at.isoformat() if packed_at else None,
        "completed_at": completed_at.isoformat() if completed_at else None,
        "shipment_ids": codes,
        "dispatch_at": None,
        "arrived_at": None,
        "eta": eta,
        "eta_basis": eta_basis,
        "stage": stage,
        "notes": notes,
    }


def load_tracking_evidence(conn, destination, skus, *, days=90, as_of=None):
    """Load bounded, exact-shop evidence from a caller-supplied read connection.

    Missing optional schema is partial evidence, not zero stock or zero shipped.
    A missing stable source ID, broken core schema, or row overflow is unavailable.
    Database faults propagate so an outage cannot appear to be an empty ledger.
    """
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
        raise ValueError("Tracking window must be 1–365 days")
    if isinstance(skus, str):
        raise ValueError("skus must be a sequence of SKU strings")
    sku_list = sorted({str(sku).strip() for sku in skus if sku is not None and str(sku).strip()})
    if len(sku_list) > MAX_SKUS:
        raise ValueError("At most 500 distinct SKUs may be queried")
    sid = str(destination.get("sid") or "").strip()
    shop = str(destination.get("name") or "").strip()
    if not sid or not shop:
        raise ValueError("An authorized SID and exact shop name are required")
    observed_at = _as_of(as_of)
    since = observed_at - timedelta(days=days)
    result = {"status": "available", "available": True, "items": [], "schema_issues": [],
              "window": {"days": days, "since": since.isoformat(), "as_of": observed_at.isoformat()}}
    if not sku_list:
        return result
    schema = inspect(conn)
    columns = {}
    for table in _REQUIRED | _OPTIONAL:
        columns[table] = {column["name"] for column in schema.get_columns(table)} if schema.has_table(table) else set()
    missing_core = [f"{table}.{column}" for table, required in _REQUIRED.items() for column in sorted(required - columns[table])]
    if missing_core:
        result.update(status="unavailable", available=False, schema_issues=missing_core)
        return result
    result["schema_issues"] = [f"{table}.{column}" for table, optional in _OPTIONAL.items()
                               for column in sorted(optional - columns[table])]
    if result["schema_issues"]:
        result["status"] = "partial"
    destination_exists = conn.execute(text("SELECT /*+ MAX_EXECUTION_TIME(8000) */ 1 FROM amz_shop_list "
                                          "WHERE sid=:sid AND Shop_Name=:shop LIMIT 1"), {"sid": sid, "shop": shop}).first()
    if destination_exists is None:
        result.update(status="unavailable", available=False, schema_issues=["destination_identity_not_found"])
        return result

    def selected(table, alias, column, output=None):
        expression = f"{alias}.{column}" if column in columns[table] else "NULL"
        return f"{expression} AS {output or column}"

    fields = ["sd.id AS source_line_id", "sd.serial_number", "sd.delivery_store AS shop", "sd.sku_code AS sku",
              "sp.status AS approval_status", "sp.start_time AS created_at"]
    fields += [selected("sku_details", "sd", source, output) for source, output in
               (("plan_quantity", "plan_qty"), ("actual_quantity", "actual_qty"), ("msku", "source_msku"),
                ("fnsku", "source_fnsku"), ("transport_channel", "transport_channel"))]
    fields += [selected("shipping_process", "sp", source, output) for source, output in
               (("end_time", "completed_at"), ("current_node", "current_node"),
                ("instance_code", "instance_code"), ("transport_mode", "transport_mode"))]
    if {"raw_data", "current_node"} <= columns["shipping_process"]:
        fields.append("""CASE WHEN (UPPER(sp.status)='APPROVED' OR
            (UPPER(sp.status)='PENDING' AND TRIM(sp.current_node) IN ('提交发票附件','仓库物流审批')))
            AND JSON_VALID(sp.raw_data) THEN JSON_EXTRACT(sp.raw_data,'$.data.task_list')
            ELSE NULL END AS warehouse_tasks""")
    else:
        fields.append("NULL AS warehouse_tasks")
    query = text("SELECT /*+ MAX_EXECUTION_TIME(8000) */ " + ", ".join(fields) + """
        FROM sku_details sd JOIN shipping_process sp ON sp.serial_number=sd.serial_number
        WHERE sd.delivery_store=:shop AND sd.sku_code IN :skus
          AND sp.start_time >= :since AND sp.start_time <= :as_of
        ORDER BY sp.start_time DESC, sd.serial_number, sd.id LIMIT 5001
    """).bindparams(bindparam("skus", expanding=True))
    rows = [dict(row) for row in conn.execute(query, {"shop": shop, "skus": sku_list,
            "since": since.replace(tzinfo=None), "as_of": observed_at.replace(tzinfo=None)}).mappings()]
    ids = [_integer(row["source_line_id"]) for row in rows]
    if len(rows) > MAX_ROWS or any(line_id is None or line_id == 0 for line_id in ids) or len(set(ids)) != len(ids):
        issue = "source_row_limit_exceeded" if len(rows) > MAX_ROWS else "source_line_id_missing_or_ambiguous"
        result.update(status="unavailable", available=False, schema_issues=result["schema_issues"] + [issue])
        return result
    shipment_codes = {}
    instances = sorted({str(row["instance_code"]) for row in rows if row["instance_code"]})
    if instances and _OPTIONAL["amz_fba_info"] <= columns["amz_fba_info"]:
        query = text("""SELECT /*+ MAX_EXECUTION_TIME(8000) */ instance_code, fba_code
            FROM amz_fba_info WHERE store_name=:shop AND instance_code IN :instances
            ORDER BY instance_code, fba_code LIMIT 5001""").bindparams(bindparam("instances", expanding=True))
        shipment_rows = list(conn.execute(query, {"shop": shop, "instances": instances}).mappings())
        if len(shipment_rows) > MAX_ROWS:
            result["status"] = "partial"
            result["schema_issues"].append("shipment_row_limit_exceeded")
        else:
            for row in shipment_rows:
                shipment_codes.setdefault(str(row["instance_code"]), []).append(row["fba_code"])
    result["items"] = [normalize_formal_plan(row, shipment_ids=shipment_codes.get(str(row["instance_code"]), ()),
                                             as_of=observed_at) for row in rows]
    return result
