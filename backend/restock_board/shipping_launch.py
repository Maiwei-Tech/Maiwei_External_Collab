"""Read-only shipment-to-launch overview for the operations workbench.

Shipment evidence is scoped by shop + local SKU.  Launch evidence is only
attached when that identity resolves to exactly one current offer, and is then
proved by the offer's first positive FBA-available history row.
"""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import text

from .first_available import fetch_first_available_dates, first_available_key


_STATUSES = {"all", "launched", "pending", "unresolved"}


def _int(value):
    try:
        number = Decimal(str(value or 0))
        return int(number) if number.is_finite() else 0
    except (InvalidOperation, ValueError):
        return 0


def _iso(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    return str(value or "") or None


def _in(values, params, prefix):
    names = []
    for index, value in enumerate(values):
        name = f"{prefix}_{index}"
        params[name] = value
        names.append(f":{name}")
    return ",".join(names)


def _classify(shipment_rows, listing_rows, first_available):
    """Build one result per shipment product without guessing ambiguous offers."""
    offers_by_product = defaultdict(list)
    for row in listing_rows:
        key = (str(row.get("sid") or ""), str(row.get("local_sku") or "").casefold())
        offers_by_product[key].append(dict(row))

    items = []
    for raw in shipment_rows:
        row = dict(raw)
        key = (str(row.get("sid") or ""), str(row.get("local_sku") or "").casefold())
        offers = offers_by_product.get(key, [])
        offer = offers[0] if len(offers) == 1 else None
        first = first_available.get(first_available_key(offer)) if offer else None
        status = "launched" if first else "pending" if offer else "unresolved"
        items.append({
            "sid": str(row.get("sid") or ""),
            "shop": str(row.get("shop") or ""),
            "operator": str(row.get("operator") or ""),
            "team": str(row.get("team") or ""),
            "localSku": str(row.get("local_sku") or ""),
            "asin": str(offer.get("asin") or "") if offer else "",
            "sellerSku": str(offer.get("seller_sku") or "") if offer else "",
            "name": str(offer.get("name") or "") if offer else "",
            "imageUrl": str(offer.get("image_url") or "") if offer else "",
            "shipmentCount": _int(row.get("shipment_count")),
            "approvedShipmentCount": _int(row.get("approved_count")),
            "shippedQty": _int(row.get("shipped_qty")),
            "latestShipDate": _iso(row.get("latest_ship_date")),
            "latestApprovedAt": _iso(row.get("latest_approved_at")),
            "firstAvailableAt": _iso(first),
            "launchStatus": status,
            "identityNote": (
                "" if offer else
                "未找到未删除的Listing Offer" if not offers else
                f"同一店铺和本地SKU关联到{len(offers)}个Listing Offer"
            ),
        })
    return items


def empty_payload(*, page=1, size=25):
    return {
        "asOf": datetime.now().isoformat(timespec="seconds"),
        "summary": {"shipmentProducts": 0, "launchedProducts": 0,
                    "pendingLaunchProducts": 0, "unresolvedProducts": 0},
        "items": [],
        "pagination": {"page": page, "size": size, "total": 0, "totalPages": 0},
    }


def fetch_shipping_launch_progress(conn, *, sid_filter=None, operator_scope=None,
                                   shop="all", operator="all", team="all",
                                   search=None, status="all", page=1, size=25):
    if status not in _STATUSES:
        raise ValueError("unsupported launch status")
    if sid_filter == [] or operator_scope == []:
        return empty_payload(page=page, size=size)

    params = {}
    where = ["(sd.actual_quantity > 0 OR sd.plan_quantity > 0)",
             "sp.end_time IS NOT NULL AND TRIM(CAST(sp.end_time AS CHAR)) <> ''",
             "(sp.status IS NULL OR sp.status NOT IN ('CANCELED','REJECTED'))"]
    if sid_filter is not None:
        where.append(f"s.sid IN ({_in([str(v) for v in sid_filter], params, 'sid')})")
    if operator_scope is not None:
        where.append(f"s.Merchandising IN ({_in(operator_scope, params, 'owner')})")
    for column, value, name in (("s.Shop_Name", shop, "shop"),
                                ("s.Merchandising", operator, "operator"),
                                ("s.Marketing_Team", team, "team")):
        if value and value != "all":
            params[name] = value
            where.append(f"{column}=:{name}")

    shipment_rows = [dict(row) for row in conn.execute(text(f"""
        SELECT s.sid, s.Shop_Name AS shop, s.Merchandising AS operator,
               COALESCE(s.Marketing_Team,'') AS team, sd.sku_code AS local_sku,
               COUNT(DISTINCT sd.serial_number) AS shipment_count,
               COUNT(DISTINCT CASE WHEN sp.status='APPROVED' THEN sd.serial_number END) AS approved_count,
               SUM(COALESCE(NULLIF(sd.actual_quantity,0),sd.plan_quantity,0)) AS shipped_qty,
               MAX(sp.end_time) AS latest_ship_date,
               MAX(CASE WHEN sp.status='APPROVED' THEN sp.end_time END) AS latest_approved_at
        FROM sku_details sd
        JOIN amz_shop_list s ON s.Shop_Name=sd.delivery_store
        LEFT JOIN shipping_process sp ON sp.serial_number=sd.serial_number
        WHERE {' AND '.join(where)}
        GROUP BY s.sid,s.Shop_Name,s.Merchandising,s.Marketing_Team,sd.sku_code
    """), params).mappings()]
    if not shipment_rows:
        return empty_payload(page=page, size=size)

    listing_rows = []
    for offset in range(0, len(shipment_rows), 200):
        listing_params = {}
        batch_pairs = []
        for index, row in enumerate(shipment_rows[offset:offset + 200]):
            listing_params[f"lsid_{index}"] = row["sid"]
            listing_params[f"lsku_{index}"] = row["local_sku"]
            batch_pairs.append(f"(l.sid=:lsid_{index} AND l.local_sku=:lsku_{index})")
        listing_rows.extend(dict(row) for row in conn.execute(text(f"""
            SELECT l.sid,l.asin,l.seller_sku,l.local_sku,
                   COALESCE(l.local_name,l.item_name,'') AS name,
                   COALESCE(l.small_image_url,'') AS image_url
            FROM listing l
            WHERE l.is_delete='0' AND ({' OR '.join(batch_pairs)})
            GROUP BY l.sid,l.asin,l.seller_sku,l.local_sku,l.local_name,l.item_name,l.small_image_url
        """), listing_params).mappings())

    offer_counts = defaultdict(int)
    for row in listing_rows:
        offer_counts[(str(row["sid"]), str(row["local_sku"]).casefold())] += 1
    offers = [row for row in listing_rows
              if offer_counts[(str(row["sid"]), str(row["local_sku"]).casefold())] == 1]
    first_available = fetch_first_available_dates(conn, offers, use_cache=True)
    items = _classify(shipment_rows, listing_rows, first_available)

    terms = [part.strip().casefold() for part in str(search or "").splitlines() if part.strip()]
    if terms:
        def matches(item):
            haystack = " ".join(str(item.get(key) or "") for key in
                                ("localSku", "asin", "sellerSku", "name", "shop")).casefold()
            return any(term in haystack for term in terms)
        items = [item for item in items if matches(item)]

    summary = {
        "shipmentProducts": len(items),
        "launchedProducts": sum(item["launchStatus"] == "launched" for item in items),
        "pendingLaunchProducts": sum(item["launchStatus"] == "pending" for item in items),
        "unresolvedProducts": sum(item["launchStatus"] == "unresolved" for item in items),
    }
    if status != "all":
        items = [item for item in items if item["launchStatus"] == status]
    order = {"pending": 0, "unresolved": 1, "launched": 2}
    items.sort(key=lambda item: (item["sid"], item["localSku"]))
    items.sort(key=lambda item: str(item.get("latestShipDate") or ""), reverse=True)
    items.sort(key=lambda item: order[item["launchStatus"]])
    total = len(items)
    start = (page - 1) * size
    return {
        "asOf": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "items": items[start:start + size],
        "pagination": {"page": page, "size": size, "total": total,
                       "totalPages": (total + size - 1) // size},
    }
