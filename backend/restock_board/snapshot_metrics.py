"""Read-only metrics of the published puhuo snapshot, shared by home and drilldown.

These are saved facts, not today's operating queue or a recomputed forecast.
The caller must supply both store and operator ACL in ``scope_sql``.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

TABLE = "restock_suggestion_daily_snapshot"
VERSION = "published-restock-20261028-v1"
CN_TZ = ZoneInfo("Asia/Shanghai")
FILTERS = ("all", "pending", "fba_zero", "low_cover", "gap", "eta_unknown", "unestimable")
COUNT_FIELDS = {
    "pending": "needProcessSku", "fba_zero": "fbaZeroSku", "low_cover": "lowCoverSku",
    "gap": "gapSku", "eta_unknown": "etaUnknownSku", "unestimable": "unestimableSku",
}


def effective_qty_sql(alias="t", channel=None):
    channels = (channel,) if channel else ("air", "kahang", "sea")
    return "(" + " + ".join(
        f"COALESCE({alias}.ops_suggested_{part}_qty, {alias}.suggested_{part}_qty, 0)"
        for part in channels
    ) + ")"


def risk_sql(alias="t"):
    valid_days = f"({alias}.daily_sales > 0 AND {alias}.stock_days IS NOT NULL AND {alias}.stock_days >= 0)"
    known_zero = f"({alias}.fba_available IS NOT NULL AND {alias}.fba_available <= 0)"
    low_cover = f"({alias}.fba_available > 0 AND {valid_days} AND {alias}.stock_days < 15)"
    gap = f"({alias}.daily_sales > 0 AND {alias}.bridge_state = 'gap')"
    unknown = (
        f"({alias}.fba_available IS NULL OR {alias}.daily_sales IS NULL OR {alias}.daily_sales <= 0"
        f" OR {alias}.stock_days IS NULL OR {alias}.stock_days < 0)"
    )
    return {
        "all": "1=1", "fba_zero": known_zero, "low_cover": low_cover, "gap": gap,
        "eta_unknown": f"({alias}.bridge_state = 'eta_unknown')", "unestimable": unknown,
        
        "pending": f"({effective_qty_sql(alias)} > 0 OR ({valid_days} AND {alias}.stock_days < 30) OR {known_zero} OR {gap})",
    }


def summary_select_sql(alias="t"):
    predicates = risk_sql(alias)
    counts = [f"SUM(CASE WHEN {predicates[key]} THEN 1 ELSE 0 END) AS {key}_count" for key in COUNT_FIELDS]
    return ",\n".join([
        "COUNT(*) AS sku_count", f"MIN({alias}.generated_at) AS generated_at_start",
        f"MAX({alias}.generated_at) AS generated_at_end", *counts,
        f"COALESCE(SUM({effective_qty_sql(alias)}), 0) AS suggested_total_qty",
        *[f"COALESCE(SUM({effective_qty_sql(alias, channel)}), 0) AS suggested_{channel}_qty"
          for channel in ("air", "kahang", "sea")],
    ])


def _time(value):
    return value.strftime("%Y-%m-%d %H:%M:%S") if isinstance(value, datetime) else str(value or "") or None


def _number(value):
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def metrics_payload(snapshot_date=None, row=None, *, available=True, reason=None):
    row = row or {}
    summary = {field: int(row.get(f"{key}_count") or 0) for key, field in COUNT_FIELDS.items()}
    summary.update({
        "skuCount": int(row.get("sku_count") or 0),
        "suggestedTotalQty": int(row.get("suggested_total_qty") or 0),
        **{f"suggested{channel.title()}Qty": int(row.get(f"suggested_{channel}_qty") or 0)
           for channel in ("air", "kahang", "sea")},
    })
    
    if not available:
        summary = {key: None for key in summary}
    return {
        "available": available, "reason": reason,
        "snapshotDate": str(snapshot_date)[:10] if snapshot_date else None,
        "generatedAtStart": _time(row.get("generated_at_start")),
        "generatedAtEnd": _time(row.get("generated_at_end")),
        "statisticsGeneratedAt": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "scope": "puhuo", "unit": "商品行", "quantityUnit": "件",
        "countsMayOverlap": True, "metricVersion": VERSION, "summary": summary,
        "rowGrain": "snapshot_date + shop + asin + seller_sku",
        "pendingDefinition": "有正建议量、有效日均且现货不足30天、FBA无可售或已存预计到货断层的商品行并集；无法估算、交期未知不单独计入",
        "forecastBasis": "正式快照保存的到货衔接状态；ETA为当时估计，不是实时库存或到货承诺",
    }


def load_metrics(conn, *, scope_sql, params, snapshot_date=None,
                 include_publication=False, expected_publication=None):
    """Only MAX/aggregate queries; never load every row's large payload_json."""
    params = dict(params)
    if not snapshot_date:
        params["metrics_today"] = datetime.now(CN_TZ).date().isoformat()
        latest = conn.execute(text(f"""
            SELECT /*+ MAX_EXECUTION_TIME(8000) */ t.snapshot_date
            FROM {TABLE} t
            WHERE t.snapshot_date <= :metrics_today {scope_sql}
            ORDER BY t.snapshot_date DESC LIMIT 1
        """), params).mappings().first()
        snapshot_date = latest.get("snapshot_date") if latest else None
    publication = {"publicationVersion": None} if include_publication else {}
    if not snapshot_date:
        return {**metrics_payload(available=False, reason="no_snapshot"), **publication}
    snapshot_date = str(snapshot_date)[:10]
    params["metrics_date"] = snapshot_date
    row = conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ {summary_select_sql()}
        FROM {TABLE} t
        WHERE t.snapshot_date = :metrics_date {scope_sql}
    """), params).mappings().first() or {}
    if not row.get("sku_count"):
        return {**metrics_payload(snapshot_date, row, available=False, reason="no_snapshot"), **publication}
    if include_publication:
        from .publication_version import publication_version
        publication["publicationVersion"] = publication_version(conn, snapshot_date, expected_publication)
    return {**metrics_payload(snapshot_date, row), **publication}


def _saved_timeline(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("baseline"), dict):
        return None
    
    
    fields = ("version", "asOf", "anchor", "arrivalMeaning", "timingPolicy", "onHand", "baseline", "baselineSupplies")
    return {key: raw[key] for key in fields if key in raw}


def normalize_snapshot_row(row):
    timeline = _saved_timeline(row.get("saved_timeline"))
    return {
        "id": int(row["id"]), "shop": row.get("shop") or "",
        "operator": row.get("operator_name") or "", "asin": row.get("asin") or "",
        "sellerSku": row.get("seller_sku") or "", "localSku": row.get("local_sku") or "",
        "name": row.get("product_name") or row.get("english_name") or "",
        "snapshotDate": str(row.get("snapshot_date") or "")[:10],
        "generatedAt": _time(row.get("generated_at")), "opsUpdatedAt": _time(row.get("ops_updated_at")),
        "fbaAvailable": _number(row.get("fba_available")), "dailySales": _number(row.get("daily_sales")),
        "stockDays": _number(row.get("stock_days")), "bridgeState": row.get("bridge_state") or "",
        "suggestedTotalQty": int(row.get("effective_qty") or 0),
        "systemSuggestedTotalQty": int(row.get("suggested_total_qty") or 0),
        "riskFlags": [key for key in COUNT_FIELDS if row.get(f"flag_{key}")],
        "timeline": timeline, "timelineSource": "stored_snapshot" if timeline else "unavailable",
    }


def load_metric_rows(conn, *, scope_sql, params, snapshot_date, risk, page, size):
    if risk not in FILTERS:
        raise ValueError("Unsupported snapshot risk filter")
    if not snapshot_date:
        return [], 0
    predicates = risk_sql()
    params = {**params, "metrics_date": snapshot_date, "metrics_limit": size, "metrics_offset": (page - 1) * size}
    where = f"t.snapshot_date = :metrics_date {scope_sql} AND {predicates[risk]}"
    total = conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */ COUNT(*) AS total
        FROM {TABLE} t WHERE {where}
    """), params).mappings().first() or {}
    flags = ", ".join(f"CASE WHEN {predicates[key]} THEN 1 ELSE 0 END AS flag_{key}" for key in COUNT_FIELDS)
    rows = conn.execute(text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(8000) */
            t.id, t.snapshot_date, t.generated_at, t.ops_updated_at,
            t.shop, t.operator_name, t.asin, t.seller_sku, t.local_sku, t.product_name, t.english_name,
            t.fba_available, t.daily_sales, t.stock_days, t.bridge_state, t.suggested_total_qty,
            {effective_qty_sql()} AS effective_qty, {flags},
            CASE WHEN JSON_VALID(t.payload_json)
                 THEN JSON_EXTRACT(t.payload_json, '$.supplyTimeline') ELSE NULL END AS saved_timeline
        FROM {TABLE} t WHERE {where}
        ORDER BY t.shop, t.asin, t.seller_sku, t.id
        LIMIT :metrics_limit OFFSET :metrics_offset
    """), params).mappings().all()
    return [normalize_snapshot_row(row) for row in rows], int(total.get("total") or 0)
