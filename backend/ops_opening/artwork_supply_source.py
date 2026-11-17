"""Read purchase and artwork evidence for an already authorized opening cohort."""
from collections import defaultdict
from datetime import date, datetime, time
import logging

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from listing import queries as q
from listing.constants import (
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE, LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_TASKS_TABLE, LISTING_PRODUCT_MASTER_TABLE, PRODUCTS_TABLE,
)
from listing.db import get_db_engine
from listing.services.artwork_deadline_purchase import (
    MAX_CANDIDATES, MAX_FACT_ROWS, PurchaseLinks, _recipe, _refs, _time, load_first_purchases,
)
from ops_opening.source import ZONE, sku_key
from ops_opening.artwork_trace_source import load_trace_targets


_BATCH = 400
_SHARED = {"combo", "variant_shared"}
_RETURNED = {"returned", "已打回"}
_NO_ART = {"not_required", "无需作图"}
_NO_DESIGNER = {"", "未分配", "待分配", "无", "不做", "先不做"}
_DELIVERY_TIME = "COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at)"
log = logging.getLogger(__name__)


def _rows(conn, sql, ids, limit):
    stmt = text(sql + " LIMIT :row_limit").bindparams(bindparam("ids", expanding=True))
    ids = sorted(set(ids))
    for offset in range(0, len(ids), _BATCH):
        chunk = ids[offset:offset + _BATCH]
        rows = conn.execute(stmt, {"ids": chunk, "row_limit": limit + 1}).mappings().all()
        if len(rows) > limit:
            raise ValueError("开品作图关联超出核对上限")
        yield from rows


def _product_sql():
    
    
    return f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ p.id AS product_id, p.sku, p.is_combo, p.sku_list,
               m.sku IS NOT NULL AS artwork_master_present,
               COALESCE(t.task_status, m.artwork_status, '') AS status,
               COALESCE(t.artwork_required, m.artwork_required) AS required,
               COALESCE(NULLIF(TRIM(t.designer), ''), TRIM(m.designer), '') AS designer,
               t.confirmed_at, t.assigned_at, {_DELIVERY_TIME} AS delivered_at,
               {q._artwork_done_state_expr("p.sku")} AS done,
               ag.group_id, ag.group_type, ag.group_status, ag.group_designer,
               ag.group_assigned_at, ag.group_completed_at
        FROM {PRODUCTS_TABLE} p
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku=p.sku
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku=p.sku
        LEFT JOIN (
            SELECT gm.sku, g.id AS group_id, g.group_type, g.task_status AS group_status,
                   TRIM(g.designer) AS group_designer, g.assigned_at AS group_assigned_at,
                   g.completed_at AS group_completed_at
            FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
            JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id=gm.group_id AND g.status='active'
        ) ag ON ag.sku=p.sku
        WHERE p.id IN :ids"""


def _shared_sql():
    
    
    return f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ gm.group_id,
               MIN(CASE WHEN {q._artwork_done_state_expr("gm.sku")} THEN 1 ELSE 0 END) AS all_done,
               MAX(CASE WHEN COALESCE(t.task_status,m.artwork_status,'')='revision_pending'
                        THEN 1 ELSE 0 END) AS reopened,
               CASE WHEN COUNT(*)=COUNT({_DELIVERY_TIME}) THEN MAX({_DELIVERY_TIME}) END AS delivered_at
        FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku=gm.sku
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku=gm.sku
        WHERE gm.group_id IN :ids GROUP BY gm.group_id"""


def _day(value, clock):
    if value is None:
        return None
    when = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if when.tzinfo:
        when = when.astimezone(ZONE).replace(tzinfo=None)
    return when.date() if when <= clock else None


def _artwork(row, shared, clock):
    status, group_status = row["status"], row["group_status"]
    common = row["group_type"] in _SHARED
    confirmed = _day(row["confirmed_at"], clock)
    assignment_time = row["group_assigned_at"] or row["assigned_at"]
    assigned = _day(assignment_time, clock)
    delivered_at = row["delivered_at"] or row["group_completed_at"]
    if common:
        done = not shared["reopened"] and (group_status == "done" or shared["all_done"])
        delivered_at = row["group_completed_at"] or shared["delivered_at"]
    else:
        done = row["done"] or group_status == "done"
    delivered = _day(delivered_at, clock) if done else None
    designer = row["group_designer"] or row["designer"] or ""
    if status in _RETURNED or group_status in _RETURNED:
        state = "returned"
    elif status in _NO_ART or group_status in _NO_ART or row["required"] == 0:
        state = "not_required"
    elif done and "revision_pending" not in (status, group_status):
        state = "unknown" if delivered_at and not delivered else "delivered"
    elif designer not in _NO_DESIGNER:
        state = "unknown" if assignment_time and not assigned else "in_progress"
    elif row["group_id"] or (row["required"] == 1 and confirmed and status != "unconfirmed"):
        state = "pending"
    elif status in ("", "unconfirmed") and row["required"] is None:
        state = "unconfirmed"
    else:
        
        state = "unknown"
    return {
        "artwork_state": state,
        "artwork_master_present": bool(row["artwork_master_present"]),
        "work_key": f"group:{row['group_id']}" if common else f"sku:{sku_key(row['sku'])}",
        "submitted_on": confirmed if state in ("pending", "in_progress", "returned", "delivered") else None,
        "assigned_on": assigned if state in ("in_progress", "delivered") else None,
        "delivered_on": delivered if state == "delivered" else None,
    }


def _arrival(status, received=None, expected=None, ordered=None):
    return {"arrival_status": status, "received_on": received, "expected_on": expected,
            "pending_ordered_on": ordered, "arrival_progress": status}


def _receipt_line(row, clock):
    
    
    entered, returned = row["quantity_entry"], row["quantity_return"]
    ordered, first, eta = (_time(row[k]) for k in ("order_time", "first_received", "expect_arrive_time"))
    if ordered is None:
        raise ValueError("到货明细与有效采购日期不一致")
    quantity = entered - returned if entered is not None and returned is not None and min(entered, returned) >= 0 else None
    if (quantity is None or quantity < 0 or (entered and not quantity) or
            (first and not ordered <= first <= clock) or (first and not entered)):
        quantity = None
    outstanding = max(0, row["quantity_real"] - entered) if row["status"] == 2 and quantity is not None else 0
    return {"sku": row["sku"], "order_sn": row["order_sn"], "ordered": ordered.date(),
            "quantity": quantity, "outstanding": outstanding,
            "day": first.date() if first and quantity and quantity > 0 else None,
            "eta": eta.date() if eta and eta.date() >= ordered.date() else None}


def _promise(lines, needed, today):
    
    
    dated = [line for line in lines if line["outstanding"] > 0 and line["eta"]]
    for line in sorted(dated, key=lambda item: (item["eta"] < today, item["eta"])):
        needed -= line["outstanding"]
        if needed <= 0:
            return line["eta"]
    return None


def _order_cover_date(lines, required, available):
    
    
    for line in sorted(lines, key=lambda r: r["ordered"]):
        booked = min(available, line["quantity"] or 0)
        available -= booked
        required -= booked + line["outstanding"]
        if required <= 0:
            return line["ordered"]
    return None


def _kit_evidence(recipe, components, lines, today):
    """One received or firmly ordered set in one linked PTP, respecting each component ratio."""
    if not recipe or {c["sku"] for c in components} != recipe or len(components) != len(recipe):
        return None
    dates = []
    expected = []
    ordered = []
    for component in components:
        ratio = component["group_rate_count"]
        if not ratio or ratio < 1 or (component["quantity_purchase_real"] or 0) < ratio:
            return None
        orders = _refs(component["purchase_order_sn"], "order_sn") or set()
        booked = [line for line in lines if line["sku"] == component["sku"]
                  and line["order_sn"] in orders and line["quantity"] is not None]
        arrived = min(component["quantity_entry"] or 0, sum(line["quantity"] for line in booked))
        ordered.append(_order_cover_date(booked, ratio, arrived))
        if arrived < ratio:
            if arrived + sum(line["outstanding"] for line in booked) < ratio:
                return None
            expected.append(_promise(booked, ratio - arrived, today))
            continue
        
        
        receipts = [line for line in booked if line["quantity"] > 0]
        dates.append(receipts[0]["day"] if ratio == 1 and len(receipts) == 1 else None)
    if expected:
        
        overdue = [day for day in expected if day and day < today]
        eta = max(overdue) if overdue else (max(expected) if all(expected) else None)
        return _arrival("pending", expected=eta, ordered=max(ordered) if all(ordered) else None)
    return _arrival("received", received=max(dates) if all(dates) else None)


def _load_arrivals(conn, rows, links, clock):
    json_time = "JSON_EXTRACT(i.raw_json, '$.first_receive_time')"
    if conn.dialect.name == "mysql":
        json_time = f"JSON_UNQUOTE({json_time})"
    sql = f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ i.order_sn,i.item_id,i.sku,i.quantity_entry,
               i.quantity_return,i.quantity_real,i.expect_arrive_time,o.order_time,o.status,
               CASE WHEN JSON_VALID(i.raw_json) THEN {json_time} END AS first_received
        FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
        WHERE (i.order_sn,i.item_id) IN :ids"""
    by_root = defaultdict(list)
    count = 0
    for row in _rows(conn, sql, links.lines, _BATCH):
        count += 1
        line = _receipt_line(row, clock)
        for root in links.lines[(row["order_sn"], row["item_id"])]:
            by_root[root].append(line)
    if count != len(links.lines):
        raise ValueError("采购到货记录未能完整核对")

    components = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(_rows(conn, """
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ ptp_id,sku,group_rate_count,quantity_entry,quantity_purchase_real,purchase_order_sn
        FROM process_plan_item WHERE ptp_id IN :ids""", links.processes, MAX_FACT_ROWS), 1):
        if i > MAX_FACT_ROWS:
            raise ValueError("组合配件超出核对上限")
        ptp = str(row["ptp_id"])
        components[links.processes[ptp]][ptp].append(row)

    results = {}
    for product in rows:
        sku = product["sku"]
        lines = by_root[sku]
        direct = [line for line in lines if line["sku"] == sku]
        received = [line["day"] for line in direct if (line["quantity"] or 0) > 0]
        promises = []
        if any(line["outstanding"] for line in direct):
            promises.append(_arrival("pending", expected=_promise(direct, 1, clock.date()),
                                     ordered=_order_cover_date(direct, 1, 0)))
        if components.get(sku):
            recipe = _recipe(product["sku_list"])
            for kit in components[sku].values():
                proof = _kit_evidence(recipe, kit, lines, clock.date())
                if proof and proof["arrival_status"] == "received":
                    received.append(proof["received_on"])
                elif proof:
                    promises.append(proof)
        if received:
            result = _arrival("received", min(received) if all(received) else None)
        elif promises:
            dated = [p for p in promises if p["expected_on"]]
            result = min(dated, key=lambda p: (p["expected_on"] < clock.date(), p["expected_on"])) if dated else min(
                promises, key=lambda p: p["pending_ordered_on"] or date.max)
        elif not lines:
            result = _arrival("not_purchased")
        elif any((line["quantity"] or 0) > 0 for line in lines):
            result = _arrival("partial")
        else:
            result = _arrival("unknown")
        if result["arrival_status"] == "pending":
            if any((line["quantity"] or 0) > 0 for line in lines):
                result["arrival_progress"] = "partial"
            elif all(line["quantity"] == 0 and line["outstanding"] > 0 for line in lines):
                result["arrival_progress"] = "not_arrived"
            else:
                result["arrival_progress"] = "unknown"
        results[sku] = result
    return results


def _purchase_requests(conn, rows, purchases, clock):
    
    candidates = {sku_key(row["sku"]): row for row in rows}
    first, uncertain = {}, set()
    for i, pp in enumerate(_rows(conn, """
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ sku,product_id,plan_sn,quantity_plan,status,status_text,create_time
        FROM erp_purchase_plans WHERE sku IN :ids""", [row["sku"] for row in rows], 10_000), 1):
        if i > MAX_FACT_ROWS:
            raise ValueError("采购计划数量超出核对上限")
        key = sku_key(pp["sku"])
        candidate = candidates.get(key)
        if candidate is None or (pp["product_id"] and pp["product_id"] != candidate["product_id"]):
            continue
        status, label = pp["status"], pp["status_text"] or ""
        if status in (-3, 122, 124) or any(s in label for s in ("作废", "撤回", "撤销", "驳回", "草稿", "待提交")):
            continue
        created = _time(pp["create_time"])
        if created and created > clock:
            continue
        if (pp["product_id"] and pp["plan_sn"] and (pp["quantity_plan"] or 0) > 0 and created
                and (status in (-2, 2, 121) or (status == 3 and label == "部分采购"))):
            first[key] = min(first.get(key, created), created)
        else:
            uncertain.add(key)
    
    
    try:
        watermark = _time(conn.execute(text("""SELECT last_success_end_time FROM erp_purchase_plan_sync_state
                                               WHERE sync_key='purchase_plans_incremental'""")).scalar())
    except SQLAlchemyError:
        watermark = None
    requested = {}
    for key, row in candidates.items():
        confirmed = None
        if key in first or row["sku"] in purchases:
            confirmed = True
        elif key not in uncertain and watermark and watermark.date() >= clock.date():
            confirmed = False
        requested[row["sku"]] = {"purchase_requested": confirmed,
                                 "requested_on": first[key].date() if key in first else None}
    return requested


def _scoped_artwork_rows(conn, products):
    expected = {int(row["source_id"]): sku_key(row["sku"]) for row in products}
    if (len(expected) > MAX_CANDIDATES or len(set(expected.values())) != len(expected)
            or any("ph" not in sku or "-" in sku for sku in expected.values())):
        raise ValueError("开品预测 SKU 范围无效")
    rows = list(_rows(conn, _product_sql(), expected, _BATCH))
    identities = {r["product_id"]: sku_key(r["sku"]) for r in rows}
    if identities != expected or len(rows) != len(expected):
        raise ValueError("开品 SKU 身份或当前作图关联不唯一")
    groups = {r["group_id"] for r in rows if r["group_type"] in _SHARED}
    shared = {r["group_id"]: r for r in _rows(conn, _shared_sql(), groups, _BATCH)}
    if set(shared) != groups:
        raise ValueError("共用套图状态未能完整核对")
    return rows, shared


def load_product_progress_counts(conn, products, clock):
    """Only read effective orders and artwork stages. Every count is a number of distinct SKUs."""
    rows, shared = _scoped_artwork_rows(conn, products)
    purchases = load_first_purchases(conn, rows, clock)
    states = [_artwork(r, shared.get(r["group_id"]), clock)["artwork_state"] for r in rows]
    known = "unknown" not in states
    return {"opened": len(rows), "purchased": len(purchases),
            "submitted": sum(s in ("pending", "in_progress", "returned", "delivered") for s in states) if known else None,
            "in_progress": states.count("in_progress") if known else None}


def load_artwork_supply_facts(products, as_of: date):
    """Return current read-only evidence keyed by normalized SKU; fail on incomplete joins."""
    if not products:
        return {}
    now = datetime.now(ZONE).replace(tzinfo=None)
    if isinstance(as_of, datetime):
        cutoff = as_of.astimezone(ZONE).replace(tzinfo=None) if as_of.tzinfo else as_of
    else:
        cutoff = datetime.combine(as_of, time.max)
    clock = min(cutoff, now)
    with get_db_engine().connect() as conn:
        if conn.dialect.name == "mysql":
            conn.execute(text("SET TRANSACTION READ ONLY"))
        rows, shared = _scoped_artwork_rows(conn, products)
        links = PurchaseLinks()
        purchases = load_first_purchases(conn, rows, clock, links=links)
        try:
            requested = _purchase_requests(conn, rows, purchases, clock)
        except (SQLAlchemyError, ValueError) as exc:
            log.warning("opening purchase request evidence unavailable: %s", type(exc).__name__)
            requested = {r["sku"]: {"purchase_requested": True if r["sku"] in purchases else None,
                                    "requested_on": None} for r in rows}
        try:
            arrivals = _load_arrivals(conn, rows, links, clock)
            arrivals_available = True
        except (SQLAlchemyError, ValueError) as exc:
            
            log.warning("opening purchase arrival evidence unavailable: %s", type(exc).__name__)
            arrivals = {r["sku"]: _arrival("unknown" if r["sku"] in purchases else "not_purchased") for r in rows}
            arrivals_available = False
        facts = {sku_key(r["sku"]): {**_artwork(r, shared.get(r["group_id"]), clock),
                                    **requested[r["sku"]],
                                    "purchased_on": _day(purchases.get(r["sku"]), clock),
                                    "arrival_source_available": arrivals_available, **arrivals[r["sku"]]} for r in rows}
        candidates = {r["sku"]: r for r in rows if arrivals[r["sku"]]["arrival_status"] == "pending"
                      and not arrivals[r["sku"]]["expected_on"] and r["artwork_master_present"]
                      and facts[sku_key(r["sku"])]["artwork_state"] == "unconfirmed"}
        try:
            traces = load_trace_targets(conn, candidates, links)
        except (SQLAlchemyError, ValueError) as exc:
            log.warning("opening express PO source unavailable: %s", type(exc).__name__)
            traces = {sku: {"trace_reason": "unavailable"} for sku in candidates}
        for sku, target in traces.items():
            facts[sku_key(sku)].update(target)
    return facts
