"""Bounded, read-only evidence of a product's first actual purchase order.

PP links and PTP order/child pairs establish combo ownership. A shared component
SKU alone never starts its parent's deadline. All times are Shanghai wall time.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text

TZ = ZoneInfo("Asia/Shanghai")
BATCH_SIZE = 200
MAX_CANDIDATES = 20_000
MAX_BATCH_ROWS = 10_000
MAX_FACT_ROWS = 100_000


def _integer(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
        return int(number) if number.is_finite() and number == number.to_integral_value() else None
    except (ValueError, InvalidOperation):
        return None


def _time(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, datetime.min.time())
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.strip().replace("/", "-"))
        except ValueError:
            return None
    else:
        return None
    return result.astimezone(TZ).replace(tzinfo=None) if result.tzinfo else result


def _refs(value, key):
    """ERP relations can contain strings or objects; malformed data is unknown."""
    if value is None or value == "":
        return set()
    try:
        values = json.loads(value) if isinstance(value, (str, bytes)) else value
    except (TypeError, ValueError):
        return None
    if not isinstance(values, list):
        return None
    result = set()
    for item in values:
        item = item.get(key) if isinstance(item, dict) else item
        if not isinstance(item, str):
            return None
        if item.strip():
            result.add(item.strip())
    return result


def _recipe(value):
    if not value:
        return set()
    if isinstance(value, (list, tuple)):
        values = value
    elif str(value).strip().startswith("["):
        return _refs(value, "sku") or set()
    else:
        values = re.split(r"[\s,;，、；]+", str(value))
    return {item.strip().strip("\"'") for item in values if isinstance(item, str) and item.strip()}


def _same_product(expected, actual):
    if expected in (None, "", 0, "0"):
        return True
    identity = _integer(expected)
    return identity is not None and identity > 0 and identity == _integer(actual)


def _read(conn, query, values, *, lock=False):
    values = sorted(set(values))
    if len(values) > MAX_FACT_ROWS:
        raise ValueError("作图期限采购关联超出核对上限")
    records = []
    locking = " FOR UPDATE" if lock and conn.dialect.name != "sqlite" else ""
    stmt = text(query + f" LIMIT {MAX_BATCH_ROWS + 1}" + locking).bindparams(bindparam("values", expanding=True))
    for start in range(0, len(values), BATCH_SIZE):
        batch = [dict(row) for row in conn.execute(stmt, {"values": values[start:start + BATCH_SIZE]}).mappings()]
        if len(batch) > MAX_BATCH_ROWS or len(records) + len(batch) > MAX_FACT_ROWS:
            raise ValueError("作图期限采购历史超出核对上限，请缩小范围")
        records.extend(batch)
    return records


_ITEM_QUERY = """SELECT /*+ MAX_EXECUTION_TIME(8000) */
    i.order_sn,i.item_id,i.product_id,i.sku,i.plan_sn,i.relation_purchase_plan_json,
    i.quantity_real,i.is_deleted,i.source_is_delete,o.status,o.sub_status,o.order_time
    FROM erp_purchase_order_items i
    JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
    WHERE i.is_deleted=0 AND COALESCE(i.source_is_delete,0)=0
      AND o.status IN (2,9) AND COALESCE(o.sub_status,0)<>7 AND i.quantity_real>0 AND """


def _relation_predicate(dialect):
    safe_json = "CASE WHEN JSON_VALID(i.relation_purchase_plan_json) THEN i.relation_purchase_plan_json ELSE '[]' END"
    if dialect == "sqlite":
        return f"""EXISTS (SELECT 1 FROM json_each({safe_json}) refs
            WHERE TRIM(CASE WHEN refs.type='text' THEN refs.value
                WHEN refs.type='object' THEN json_extract(refs.value,'$.plan_sn') END) IN :plan_refs)"""
    
    
    return f"""(SELECT COUNT(*) FROM JSON_TABLE({safe_json}, '$[*]' COLUMNS (
        string_ref VARCHAR(255) PATH '$' NULL ON EMPTY NULL ON ERROR,
        object_ref VARCHAR(255) PATH '$.plan_sn' NULL ON EMPTY NULL ON ERROR)) refs
        WHERE TRIM(COALESCE(refs.object_ref,refs.string_ref)) IN :plan_refs) > 0"""


def _read_relations(conn, plans):
    """Scan JSON once for the whole candidate scope without locking orders."""
    if not plans:
        return []
    if len(plans) > MAX_FACT_ROWS:
        raise ValueError("作图期限采购关联超出核对上限")
    stmt = text(_ITEM_QUERY + _relation_predicate(conn.dialect.name)
                + f" LIMIT {MAX_FACT_ROWS + 1}").bindparams(bindparam("plan_refs", expanding=True))
    records = [dict(row) for row in conn.execute(stmt, {"plan_refs": sorted(plans)}).mappings()]
    if len(records) > MAX_FACT_ROWS:
        raise ValueError("作图期限采购关联超出核对上限，请缩小范围")
    return records


def _valid_order_time(item, at):
    ordered = _time(item.get("order_time"))
    if (ordered is None or ordered <= datetime(1970, 1, 1) or ordered > at
            or _integer(item.get("status")) not in (2, 9)
            or _integer(item.get("sub_status") or 0) in (None, 7)
            or _integer(item.get("is_deleted")) != 0 or _integer(item.get("source_is_delete") or 0) != 0
            or (_integer(item.get("quantity_real")) or 0) <= 0):
        return None
    return ordered


def _item_roots(item, candidates, plan_roots, order_roots):
    sku = item.get("sku")
    roots = set(order_roots.get((item["order_sn"], sku), ()))
    if sku in candidates and _same_product(candidates[sku].get("product_id"), item.get("product_id")):
        roots.add(sku)
    relations = _refs(item.get("relation_purchase_plan_json"), "plan_sn")
    if relations is not None:
        
        links = relations or {item.get("plan_sn")}
        roots.update(plan_roots[plan] for plan in links if plan in plan_roots)
    return {root for root in roots
            if sku != root or _same_product(candidates[root].get("product_id"), item.get("product_id"))}


@dataclass
class PurchaseLinks:
    """Optional, scope-checked keys for enriching these exact rows in the same transaction."""
    lines: dict = field(default_factory=dict)  
    processes: dict = field(default_factory=dict)  


def load_first_purchases(conn, rows, clock, *, lock=False, links: PurchaseLinks | None = None) -> dict[str, datetime]:
    """Return earliest valid orders; absent/ambiguous evidence has no date.

    Rows contain sku, product_id (latest productList.id), is_combo, sku_list.
    Caller must apply the candidate scope before this call and paginate after it.
    No recent-order window is used: later supplements must not reset the clock.
    """
    rows = list(rows)
    if len(rows) > MAX_CANDIDATES:
        raise ValueError("作图期限候选超过 20000 个，请缩小范围")
    at = _time(clock)
    if at is None:
        raise ValueError("作图期限核对时间无效")
    candidates = {row["sku"]: row for row in rows if row.get("sku")}
    if not candidates:
        return {}
    combos = {sku: row for sku, row in candidates.items() if _integer(row.get("is_combo")) == 1}
    plans = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */
        plan_sn,product_id,sku,is_combo,status FROM erp_purchase_plans
        WHERE is_combo=1 AND status IN (-2,2,121) AND sku IN :values""", combos, lock=lock)
    plan_roots = {
        row["plan_sn"]: row["sku"] for row in plans
        if row.get("plan_sn") and row.get("sku") in combos
        and _same_product(combos[row["sku"]].get("product_id"), row.get("product_id"))
    }
    processes = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */
        ptp_id,purchase_plan_sn,sku,sync_time FROM process_plan
        WHERE purchase_plan_sn IN :values""", plan_roots, lock=lock)
    process_roots = {}
    for process in processes:
        root = plan_roots.get(process.get("purchase_plan_sn"))
        synced = _time(process.get("sync_time"))
        if root and process.get("sku") == root and process.get("ptp_id") is not None and synced and synced <= at:
            process_roots[str(process["ptp_id"])] = root
    children = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */
        ptp_id,sku,quantity_purchase_real,purchase_order_sn FROM process_plan_item
        WHERE ptp_id IN :values""", process_roots, lock=lock)
    item_skus = set(candidates)
    for row in combos.values():
        item_skus.update(_recipe(row.get("sku_list")))
    order_roots = defaultdict(set)
    order_sns = set()
    for child in children:
        root = process_roots.get(str(child.get("ptp_id")))
        sku = child.get("sku")
        refs = _refs(child.get("purchase_order_sn"), "order_sn")
        if not root or not sku or (_integer(child.get("quantity_purchase_real")) or 0) <= 0 or refs is None:
            continue
        item_skus.add(sku)
        for order_sn in refs:
            order_roots[(order_sn, sku)].add(root)
            order_sns.add(order_sn)

    
    
    facts = {}
    for column, values in (("sku", item_skus), ("plan_sn", plan_roots), ("order_sn", order_sns)):
        for item in _read(conn, _ITEM_QUERY + f"i.{column} IN :values", values):
            facts[(item["order_sn"], item["item_id"])] = item
            if len(facts) > MAX_FACT_ROWS:
                raise ValueError("作图期限采购明细超出核对上限")
    for item in _read_relations(conn, plan_roots):
        facts[(item["order_sn"], item["item_id"])] = item
        if len(facts) > MAX_FACT_ROWS:
            raise ValueError("作图期限采购明细超出核对上限")
    if lock:
        
        
        keys = {key for key, item in facts.items() if _valid_order_time(item, at) is not None
                and _item_roots(item, candidates, plan_roots, order_roots)}
        facts = {(item["order_sn"], item["item_id"]): item
                 for item in _read(conn, _ITEM_QUERY + "(i.order_sn,i.item_id) IN :values", keys, lock=True)}
    first = {}
    if links is not None:
        links.processes.update(process_roots)
    for item in facts.values():
        ordered = _valid_order_time(item, at)
        if ordered is None:
            continue
        roots = _item_roots(item, candidates, plan_roots, order_roots)
        if roots and links is not None:
            links.lines[(item["order_sn"], item["item_id"])] = roots
        for root in roots:
            if root not in first or ordered < first[root]:
                first[root] = ordered
    return first
