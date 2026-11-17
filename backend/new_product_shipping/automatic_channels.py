"""Match transport modes to scoped shipment history without guessing a carrier."""
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from product_lifecycle.services.logistics_modes import normalize

MODES = {"空派": "air", "海派": "sea", "卡航": "land"}


def match_history(records, today):
    history = defaultdict(list)
    for row in records:
        channel = str(row.get("transport_channel") or "").strip()
        mode = normalize(channel)
        if (row.get("status") not in {"PENDING", "APPROVED"} or channel in MODES
                or mode["transport"] not in MODES.values() or mode["ambiguous"] or mode["suspended"]):
            continue
        try:
            if float(row.get("plan_quantity") or 0) <= 0:
                continue
            stamp = datetime.fromisoformat(str(row.get("start_time") or row.get("delivery_date")))
            if stamp.date() > today:
                continue
        except (TypeError, ValueError):
            continue
        shop, sku = str(row["delivery_store"]).strip().casefold(), str(row["sku_code"]).strip().casefold()
        history[(shop, sku, mode["transport"])].append((stamp.replace(tzinfo=None), channel))
    result = {}
    for key, values in history.items():
        latest = max(stamp for stamp, _ in values)
        routes = {channel for stamp, channel in values if stamp == latest}
        
        result[key] = next(iter(routes)) if len(routes) == 1 else None
    return result


def resolve_selections(conn, candidates, selections, default_mode):
    indexed = {row["key"]: row for row in candidates}
    shops = sorted({indexed[choice.key]["shop"] for choice in selections if choice.key in indexed})
    skus = sorted({indexed[choice.key]["sku"] for choice in selections if choice.key in indexed})
    query = text("""SELECT sd.delivery_store, sd.sku_code, sd.transport_channel,
                           sd.plan_quantity, sd.delivery_date, sp.start_time, sp.status
                    FROM sku_details sd JOIN shipping_process sp ON sp.serial_number=sd.serial_number
                    WHERE sd.delivery_store IN :shops AND sd.sku_code IN :skus AND sp.status IN ('PENDING', 'APPROVED')
                    ORDER BY COALESCE(sp.start_time, sd.delivery_date) DESC LIMIT 10001""").bindparams(bindparam("shops", expanding=True), bindparam("skus", expanding=True))
    records = conn.execute(query, {"shops": shops, "skus": skus}).mappings().all() if shops else []
    if len(records) > 10000:
        raise HTTPException(422, "店铺历史渠道记录过多，请缩小查询范围后核对")
    history = match_history(records, datetime.now(ZoneInfo("Asia/Shanghai")).date())
    resolved, sources = [], {}
    for choice in selections:
        mode = (choice.channel or default_mode).strip()
        row = indexed.get(choice.key)
        route, source = mode, "具体线路待确认" if mode in MODES else "原填写线路"
        if row and mode in MODES:
            shop, sku = row["shop"].strip().casefold(), row["sku"].strip().casefold()
            key = (shop, sku, MODES[mode])
            route = history.get(key)
            source = "同SKU同方式历史线路"
            if not route:
                route, source = mode, "具体线路待确认" if mode in MODES else "原填写线路"
        resolved.append(choice.model_copy(update={"channel": route}))
        sources[(choice.key, route)] = source
    return resolved, sources
