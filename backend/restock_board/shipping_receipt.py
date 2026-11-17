"""Bounded read-only evidence for inferred receipt; never a carrier/Amazon receipt."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import text


_BATCH_SIZE = 20
_HISTORY_LIMIT = 600
_LOCAL_TZ = timezone(timedelta(hours=8))


def _number(value):
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        return None
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number >= 0 and number == number.to_integral_value() else None
    except (InvalidOperation, ValueError):
        return None


def _moment(value):
    try:
        value = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return value.astimezone(_LOCAL_TZ).replace(tzinfo=None) if value.tzinfo else value
    except (TypeError, ValueError):
        return None


def _key(target, fnsku):
    return tuple(str(value or "").strip().casefold() for value in (target["shop"], target["local_sku"], fnsku))


def _identity(target):
    return tuple(target[key].casefold() for key in ("sid", "asin", "seller_sku"))


def _query_batches(conn, records, build):
    for offset in range(0, len(records), _BATCH_SIZE):
        params, queries = {}, []
        for index, record in records[offset:offset + _BATCH_SIZE]:
            values = {**record, "target_index": index}
            params.update({f"r{index}_{key}": value for key, value in values.items()})
            queries.append("(" + build(index) + ")")
        yield from conn.execute(text(" UNION ALL ".join(queries)), params).mappings().all()


def _fetch_receipt_batch(conn, clean, now):
    """Complete all three indexed query stages before releasing this batch's history."""
    fields = ("sid", "asin", "seller_sku", "shop", "local_sku")
    shipment_rows = {}
    for row in _query_batches(conn, list(enumerate(clean)), lambda i: f"""
        SELECT :r{i}_target_index AS target_index, sd.id, sd.serial_number, sd.fnsku,
               sd.actual_quantity, sd.delivery_date, sp.status, sp.end_time
        FROM sku_details sd LEFT JOIN shipping_process sp ON sp.serial_number = sd.serial_number
        WHERE sd.sku_code = :r{i}_local_sku AND sd.delivery_store = :r{i}_shop
          AND (sp.status IS NULL OR sp.status NOT IN ('CANCELED', 'REJECTED'))
          AND (sd.actual_quantity > 0 OR sd.plan_quantity > 0)
        LIMIT 2
    """):
        shipment_rows.setdefault(int(row["target_index"]), []).append(dict(row))
    candidates = []
    for index, target in enumerate(clean):
        matches = shipment_rows.get(index, [])
        if len(matches) != 1:
            continue
        shipment = matches[0]
        qty = _number(shipment.get("actual_quantity"))
        approved = _moment(shipment.get("end_time"))
        fnsku = str(shipment.get("fnsku") or "").strip()
        serial = str(shipment.get("serial_number") or "").strip()
        if shipment.get("status") != "APPROVED" or not qty or not fnsku or not serial or not approved:
            continue
        if not now - timedelta(days=90) <= approved <= now:
            continue
        candidates.append((index, {**target, "fnsku": fnsku, "serial": serial,
                                   "shipped_qty": qty, "approved_at": approved}))
    if not candidates:
        return {}
    inventory_rows = {}
    for row in _query_batches(conn, candidates, lambda i: f"""
        SELECT :r{i}_target_index AS target_index,
               l.sid, l.asin, l.seller_sku, l.local_sku, l.fnsku AS listing_fnsku,
               f.fnsku, f.name AS warehouse, f.afn_fulfillable_quantity AS available,
               f.afn_inbound_working_quantity AS working,
               f.afn_inbound_shipped_quantity AS shipped,
               f.afn_inbound_receiving_quantity AS receiving, f.sync_time
        FROM listing l JOIN amz_shop_list shop ON shop.sid = l.sid AND shop.Shop_Name = :r{i}_shop
        LEFT JOIN fba_v2 f
          ON f.asin = l.asin AND f.seller_sku = l.seller_sku AND f.fnsku = :r{i}_fnsku
         AND FIND_IN_SET(REPLACE(:r{i}_shop, ' ', ''), REPLACE(f.seller_group_name, ' ', '')) > 0
        WHERE l.sid = :r{i}_sid AND l.asin = :r{i}_asin AND l.seller_sku = :r{i}_seller_sku
          AND l.status = '1' AND l.is_delete = '0'
          AND NOT EXISTS (
              SELECT 1 FROM listing sibling
              WHERE sibling.local_sku = :r{i}_local_sku AND sibling.sid = :r{i}_sid
                AND sibling.fnsku = :r{i}_fnsku AND sibling.status = '1' AND sibling.is_delete = '0'
                AND (COALESCE(sibling.asin, '') <> l.asin
                     OR COALESCE(sibling.seller_sku, '') <> l.seller_sku)
          )
        LIMIT 2
    """):
        inventory_rows.setdefault(int(row["target_index"]), []).append(dict(row))
    ready = []
    for index, target in candidates:
        matches = inventory_rows.get(index, [])
        if len(matches) != 1:
            continue
        current = matches[0]
        if any(str(current.get(key) or "").strip().casefold() != target[key].casefold()
               for key in ("sid", "asin", "seller_sku", "local_sku", "fnsku")):
            continue
        if str(current.get("listing_fnsku") or "").strip().casefold() != target["fnsku"].casefold():
            continue
        available = _number(current.get("available"))
        inbound = [_number(current.get(key)) for key in ("working", "shipped", "receiving")]
        synced = _moment(current.get("sync_time"))
        warehouse = str(current.get("warehouse") or "").strip()
        
        if (available is None or inbound != [0, 0, 0]
                or not synced or not now - timedelta(hours=48) <= synced <= now or not warehouse):
            continue
        ready.append((index, {**target, "warehouse": warehouse, "current_available": available,
                              "current_inbound": 0, "current_sync_at": synced,
                              "history_start": now - timedelta(days=90), "history_end": synced}))
    if not ready:
        return {}

    history_rows = {}
    for row in _query_batches(conn, ready, lambda i: f"""
        SELECT :r{i}_target_index AS target_index, time, warehouse, sid, asin, msku, fnsku,
               available_inventory, fba_available, planned_stock_in,
               in_transit_standard, in_transit_actual, in_stocking
        FROM fba_history
        WHERE sid = :r{i}_sid AND asin = :r{i}_asin AND msku = :r{i}_seller_sku
          AND fnsku = :r{i}_fnsku AND warehouse = :r{i}_warehouse
          AND time >= :r{i}_history_start AND time <= :r{i}_history_end
        ORDER BY time DESC LIMIT {_HISTORY_LIMIT + 1}
    """):
        history_rows.setdefault(int(row["target_index"]), []).append(dict(row))
    result, conflicts = {}, set()
    for index, target in ready:
        rows = history_rows.get(index, [])
        if not rows or len(rows) > _HISTORY_LIMIT:
            continue
        parsed = [(_moment(row.get("time")), row) for row in rows]
        if any(stamp is None for stamp, _ in parsed) or len({stamp for stamp, _ in parsed}) != len(parsed):
            continue
        baseline = transit = received = None
        for stamp, row in sorted(parsed, key=lambda item: item[0]):
            if any(str(row.get(key) or "").strip().casefold() != str(expected).casefold() for key, expected in (
                ("sid", target["sid"]), ("asin", target["asin"]), ("msku", target["seller_sku"]),
                ("fnsku", target["fnsku"]), ("warehouse", target["warehouse"]),
            )) or not target["history_start"] <= stamp <= target["current_sync_at"]:
                continue
            available = _number(row.get("fba_available"))
            pool_available = _number(row.get("available_inventory"))
            inbound = [_number(row.get(key)) for key in (
                "planned_stock_in", "in_transit_standard", "in_transit_actual", "in_stocking")]
            if stamp <= target["approved_at"]:
                
                
                baseline = stamp if available == 0 and pool_available == 0 else None
                continue
            if baseline is None:
                continue
            
            transit_qty = max((value for value in inbound[1:] if value is not None), default=0)
            if transit is None and transit_qty >= target["shipped_qty"]:
                transit = (stamp, transit_qty)
            elif (transit is not None and stamp > transit[0] and available is not None
                  and available >= target["shipped_qty"] and inbound == [0, 0, 0, 0]):
                received = (stamp, available)
                break
        if not (baseline and transit and received):
            continue
        key = _key(target, target["fnsku"])
        if key in result and _identity(result[key]) != _identity(target):
            conflicts.add(key)
            continue
        result[key] = {key: target[key] for key in (*fields, "serial", "fnsku", "warehouse", "shipped_qty",
                                                  "current_available", "current_inbound")}
        result[key].update(current_sync_at=target["current_sync_at"].isoformat(sep=" "),
                           baseline_at=baseline.isoformat(sep=" "), baseline_available=0,
                           transit_at=transit[0].isoformat(sep=" "), transit_qty=transit[1],
                           received_at=received[0].isoformat(sep=" "), received_available=received[1],
                           received_inbound=0, shipping_count=1, shipping_scope="shop_local_sku")
    return {key: value for key, value in result.items() if key not in conflicts}


def fetch_shipping_receipt_evidence(conn, targets, *, as_of_date=None):
    """Use resolved server offers only; missing/ambiguous evidence produces no key.

    Shipment uniqueness means the exact shop/current-local-SKU indexed scope,
    not all records that might have been incorrectly filed under another SKU.
    SQL errors propagate. No network requests, writes, caches or background jobs.
    Legacy full-list callers remain supported; history is released every 20 targets.
    """
    now = (_moment(as_of_date) if isinstance(as_of_date, datetime) else
           datetime.combine(as_of_date, time.max) if isinstance(as_of_date, date) else datetime.now())
    fields = ("sid", "asin", "seller_sku", "shop", "local_sku")
    clean, seen = [], set()
    for target in targets:
        row = {key: str(target.get(key) or "").strip() for key in fields}
        signature = tuple(row[key].casefold() for key in fields)
        if all(row.values()) and signature not in seen:
            seen.add(signature)
            clean.append(row)
    result, conflicts = {}, set()
    for offset in range(0, len(clean), _BATCH_SIZE):
        for key, value in _fetch_receipt_batch(conn, clean[offset:offset + _BATCH_SIZE], now).items():
            if key in result and _identity(result[key]) != _identity(value):
                conflicts.add(key)
            else:
                result[key] = value
    return {key: value for key, value in result.items() if key not in conflicts}
