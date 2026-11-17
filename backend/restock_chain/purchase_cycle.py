"""See the collaboration README for environment and data scope."""
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import text

from restock_chain.calc import DEFAULT_PURCHASE_DAYS, percentile

MAX_DAYS = 120
SKU_MIN, SUPPLIER_MIN = 3, 5
LOOKBACK_DAYS = 180


def suggest_cycles(rows, skus):
    per_order = {}
    for r in rows:
        days = (r["received"] - r["ordered"]).days
        if not 0 <= days <= MAX_DAYS:
            continue
        key = (r["sku"], r["order_sn"])
        if key not in per_order or days > per_order[key]["days"]:
            per_order[key] = dict(days=days, ordered=r["ordered"], supplier=r["supplier_id"])
    by_sku, by_supplier, supplier_of = defaultdict(list), defaultdict(list), {}
    for (sku, _), v in per_order.items():
        by_sku[sku].append(v)
        if v["supplier"]:
            by_supplier[v["supplier"]].append(v)
            supplier_of[sku] = v["supplier"]
    out = {}
    for sku in skus:
        if len(by_sku[sku]) >= SKU_MIN:
            level, sample = "sku", by_sku[sku]
        elif supplier_of.get(sku) and len(by_supplier[supplier_of[sku]]) >= SUPPLIER_MIN:
            level, sample = "supplier", by_supplier[supplier_of[sku]]
        else:
            out[sku] = dict(days=DEFAULT_PURCHASE_DAYS, level="default", samples=0, from_=None, to=None)
            continue
        out[sku] = dict(days=percentile([v["days"] for v in sample], 0.8), level=level, samples=len(sample),
                        from_=min(v["ordered"] for v in sample), to=max(v["ordered"] for v in sample))
    return out


def _date(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    text_value = str(value).strip()
    if not text_value or text_value.startswith("0000"):
        return None
    try:
        return datetime.fromisoformat(text_value[:19]).date()
    except ValueError:
        return None


def load_rows(conn, today):
    rows = conn.execute(text("""
        SELECT i.sku, o.supplier_id, o.order_sn, COALESCE(o.order_time, o.create_time) AS ordered,
               JSON_UNQUOTE(JSON_EXTRACT(i.raw_json, '$.last_receive_time')) AS received
          FROM erp_purchase_orders o
          JOIN erp_purchase_order_items i ON i.order_sn = o.order_sn
         WHERE o.create_time >= :since AND i.is_deleted = 0
           AND COALESCE(i.quantity_real, 0) > 0
           AND COALESCE(i.quantity_entry, 0) >= i.quantity_real
           AND JSON_EXTRACT(i.raw_json, '$.last_receive_time') IS NOT NULL
    """), {"since": today - timedelta(days=LOOKBACK_DAYS)}).mappings().all()
    out = []
    for r in rows:
        ordered, received = _date(r["ordered"]), _date(r["received"])
        if r["sku"] and ordered and received:
            out.append(dict(sku=str(r["sku"]).strip(), supplier_id=r["supplier_id"], order_sn=r["order_sn"],
                            ordered=ordered, received=received))
    return out
