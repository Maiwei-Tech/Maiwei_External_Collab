"""Published snapshot membership with existing offer execution data for one page.

Risk/counts remain frozen facts. Current listing resolution only decides whether
an item can enter the existing purchase/shipping review; it never removes rows.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from .snapshot_metrics import (
    COUNT_FIELDS, TABLE, load_metrics, metrics_payload, normalize_snapshot_row,
    risk_sql, effective_qty_sql,
)


def business_today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def workbench_payload(metrics, *, business_date, page, size):
    day = metrics.get("snapshotDate")
    historical = bool(day and day != business_date.isoformat())
    return {
        **metrics, "items": [], "filterOptions": {"shops": [], "operators": []},
        "pagination": {"page": page, "size": size, "total": 0},
        "businessDate": business_date.isoformat(), "isHistorical": historical,
        "operationsAllowed": bool(metrics["available"] and day == business_date.isoformat()),
    }


def empty_workbench(*, business_date, page, size, snapshot_date=None, reason="scope_empty"):
    return workbench_payload(metrics_payload(snapshot_date, available=False, reason=reason),
                             business_date=business_date, page=page, size=size)


def _filtered_scope(scope_sql, params, shop, operator, search):
    for name, column, value in (("shop", "shop", shop), ("operator", "operator_name", operator)):
        if value and value != "all":
            params[f"workbench_{name}"] = value.strip()
            scope_sql += f" AND t.{column} = :workbench_{name}"
    if search and search.strip():
        
        value = search.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params["workbench_search"] = f"%{value}%"
        scope_sql += " AND (" + " OR ".join(
            f"t.{column} LIKE :workbench_search ESCAPE '!'"
            for column in ("local_sku", "asin", "seller_sku", "product_name", "english_name")
        ) + ")"
    return scope_sql


def _operation_block(item, raw, operations_allowed):
    if not operations_allowed:
        return "历史快照仅供核对，请切换今日备货后办理"
    if raw.get("current_listing_status") == "0":
        return "当前链接已停售，请先核对上架状态；不能按旧备货建议办理"
    if not str(raw.get("resolved_sid") or "").strip() or not all(str(item.get(key) or "").strip()
               for key in ("sid", "shop", "operator", "asin", "sku", "localSku")):
        return "当前在售商品身份或运营归属未核实，请先核对"
    original_sku = str(raw.get("local_sku") or "").strip().casefold()
    if not original_sku or original_sku != str(item["localSku"]).strip().casefold():
        return "当前商品与原快照本地SKU不一致，请先核对"
    if item.get("executionAdviceStatus") in {"invalid", "identity_mismatch", "unsupported_version"}:
        return item.get("executionAdviceNote") or "执行建议待核，暂不能办理"
    generated = str(raw.get("generated_at") or "").strip()
    try:
        datetime.fromisoformat(generated)
    except ValueError:
        return "快照生成时间未核实，暂不能办理"
    return None


def load_workbench(conn, *, scope_sql, params, snapshot_date, risk, page, size,
                   business_date, shop="all", operator="all", search=None,
                   attach_identities, normalize_row, current_offer_scope_sql="",
                   include_publication=False, expected_publication=None):
    """Every query is read-only; only the selected page loads payload_json."""
    filtered_params = dict(params)
    filtered_scope = _filtered_scope(scope_sql, filtered_params, shop, operator, search)
    
    
    unfiltered = None
    if not snapshot_date:
        unfiltered = load_metrics(conn, scope_sql=scope_sql, params=params)
        snapshot_date = unfiltered["snapshotDate"]
    metrics = unfiltered if unfiltered is not None and (
        not snapshot_date or filtered_scope == scope_sql
    ) else load_metrics(conn, scope_sql=filtered_scope, params=filtered_params,
                        snapshot_date=snapshot_date)
    result = workbench_payload(metrics, business_date=business_date, page=page, size=size)
    if include_publication:
        result["publicationVersion"] = None
    result["risk"] = risk
    day = metrics["snapshotDate"]
    if not day:
        return result

    options = conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ DISTINCT t.shop, t.operator_name
        FROM {TABLE} t WHERE t.snapshot_date = :workbench_date {scope_sql}
        ORDER BY t.shop, t.operator_name
    """), {**params, "workbench_date": day}).mappings().all()
    result["filterOptions"] = {
        "shops": sorted({str(row["shop"]) for row in options if row["shop"]}),
        "operators": sorted({str(row["operator_name"]) for row in options if row["operator_name"]}),
    }
    if include_publication and options:
        from .publication_version import publication_version
        result["publicationVersion"] = publication_version(conn, day, expected_publication)
    if not metrics["available"]:
        return result
    count_field = COUNT_FIELDS.get(risk, "skuCount")
    result["pagination"]["total"] = metrics["summary"][count_field]
    predicates = risk_sql()
    flags = ", ".join(f"CASE WHEN {predicates[key]} THEN 1 ELSE 0 END AS flag_{key}" for key in COUNT_FIELDS)
    priority = ", ".join(f"CASE WHEN {predicates[key]} THEN 1 ELSE 0 END DESC"
                         for key in ("fba_zero", "gap", "low_cover", "pending"))
    
    
    current_offer = f"""FROM amz_shop_list ws
        JOIN listing wl ON wl.sid = CAST(ws.sid AS CHAR)
        WHERE ws.Shop_Name = t.shop AND wl.asin = t.asin
          AND wl.seller_sku = t.seller_sku AND wl.local_sku = t.local_sku
          AND wl.is_delete = '0' {current_offer_scope_sql}"""
    active_count = f"(SELECT COUNT(DISTINCT wl.sid) {current_offer} AND wl.status = '1')"
    page_params = {**filtered_params, "workbench_date": day, "workbench_limit": size,
                   "workbench_offset": (page - 1) * size}
    descriptors = [dict(row) for row in conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ t.id, {flags},
            CASE WHEN {active_count} = 1 THEN 1 ELSE 0 END AS current_offer_ready
        FROM {TABLE} t
        WHERE t.snapshot_date = :workbench_date {filtered_scope} AND {predicates[risk]}
        ORDER BY current_offer_ready DESC, {priority}, t.shop, t.asin, t.seller_sku, t.id
        LIMIT :workbench_limit OFFSET :workbench_offset
    """), page_params).mappings().all()]
    if not descriptors:
        return result
    page_params.update({f"workbench_id_{index}": row["id"] for index, row in enumerate(descriptors)})
    ids = ", ".join(f":workbench_id_{index}" for index in range(len(descriptors)))
    raw_by_id = {row["id"]: dict(row) for row in conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ t.*,
            {effective_qty_sql()} AS effective_qty,
            CASE WHEN {active_count} > 0 THEN '1'
                 WHEN EXISTS (SELECT 1 {current_offer} AND wl.status = '0') THEN '0'
                 ELSE NULL END AS current_listing_status,
            CASE WHEN JSON_VALID(t.payload_json)
                 THEN JSON_EXTRACT(t.payload_json, '$.supplyTimeline') ELSE NULL END AS saved_timeline
        FROM {TABLE} t
        WHERE t.snapshot_date = :workbench_date {filtered_scope} AND t.id IN ({ids})
    """), page_params).mappings().all()}
    if len(raw_by_id) != len(descriptors):
        raise RuntimeError("Snapshot rows changed during pagination")
    raw_rows = [{**raw_by_id[row["id"]], **row} for row in descriptors]
    attach_identities(raw_rows)
    for raw in raw_rows:
        item = normalize_row(raw)
        saved = normalize_snapshot_row(raw)
        
        
        item.update({"fba": saved["fbaAvailable"], "rate": saved["dailySales"],
                     "stockDays": saved["stockDays"], "riskFlags": saved["riskFlags"],
                     "listingStatus": raw.get("current_listing_status"),
                     "listingStatusLabel": {"0": "停售", "1": "在售"}.get(raw.get("current_listing_status"), "状态待核")})
        for target, source in (("s7", "sales_7d"), ("s14", "sales_14d"), ("s30", "sales_30d"),
                               ("s90", "sales_90d"), ("reserved", "fba_reserved"),
                               ("local", "local_stock"), ("buying", "purchasing_qty"),
                               ("airTransit", "inbound_air"), ("seaTransit", "inbound_sea")):
            if raw.get(source) is None:
                item[target] = None
        item["snapshotFacts"] = {key: saved[key] for key in (
            "fbaAvailable", "dailySales", "stockDays", "suggestedTotalQty", "bridgeState",
            "generatedAt", "timeline", "timelineSource",
        )}
        reason = _operation_block(item, raw, result["operationsAllowed"])
        item.update({"operationsAllowed": reason is None, "operationBlockedReason": reason,
                     "canSave": False})
        result["items"].append(item)
    return result
