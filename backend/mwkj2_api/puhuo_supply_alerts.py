"""Read-only PH supply reminders. No purchasing, notification or snapshot writes."""
from collections import defaultdict
from datetime import date, timedelta
import math

from fastapi import HTTPException
from sqlalchemy import text

from perf_cache import TTLCache

HEAD_GRADES = frozenset(("S", "A", "新S", "新A"))
CACHE = TTLCache(ttl=120, max_entries=16)


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError):
        return None


def day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def stockout_evidence(stock, orders, today):
    """Known zero observations on >=3 completed days this week; gaps are unknown."""
    cursor = today - timedelta(days=1)
    days = 0
    while days < 35 and number(stock.get(cursor.isoformat())) == 0:
        days += 1
        cursor -= timedelta(days=1)
    week_start = today - timedelta(days=today.weekday())
    week_days = min(days, (today-week_start).days)
    start = today - timedelta(days=days)
    sales = [d for d, count in orders.items() if day(d) and
             start-timedelta(days=30) <= day(d) < start and (number(count) or 0) > 0]
    return {"qualified": week_days >= 3 and bool(sales), "days": days,
            "weekDays": week_days, "since": start.isoformat() if days else None,
            "lastSale": max(sales) if sales else None}


def classify(row, daily, today, snapshot_date, orders=None, stock=None):
    """Missing daily observations never satisfy the seven-day trigger."""
    dates = [today - timedelta(days=i) for i in range(7, 0, -1)]
    values = [number(daily.get(d.isoformat())) for d in dates]
    complete = all(v is not None for v in values)
    order_values = [number((orders or {}).get(d.isoformat())) for d in dates]
    qualified = all(v is not None and v >= 5 for v in order_values)
    rate = sum(values) / 7 if complete else None
    fba = number(row.get("fba_available"))
    coverage = fba / rate if fba is not None and rate and rate > 0 else None
    stale = snapshot_date is None or not 0 <= (today - snapshot_date).days <= 2
    grade = str(row.get("grade") or "")
    is_new = grade.startswith("新") or grade == "NEW"
    eta_options = []
    for channel in ("air", "sea"):
        qty = number(row.get(f"inbound_{channel}"))
        eta = day(row.get(f"inbound_{channel}_eta_date"))
        if qty and eta and eta >= today:
            eta_options.append(eta)
    eta = min(eta_options) if eta_options else None
    arrival_days = (eta - today).days if eta else None
    inbound = number(row.get("in_transit"))
    alerts = []
    outage = stockout_evidence(stock or {}, orders or {}, today)
    category = str(row.get("category") or "")
    costume = any(word in category.lower() for word in ("装扮", "扮装", "costume", "dress-up"))
    if not stale and fba == 0 and outage["qualified"]:
        alerts.append(("urgent", "本周连续断货≥3天", "断货前有出单；核对已有采购及到货衔接后确认补货"))
    if grade in HEAD_GRADES:
        if stale or fba is None:
            alerts.append(("head", "待核实", "库存快照过期或近7天数据不完整"))
        elif fba == 0:
            alerts.append(("head", "已断货", "核实在途到货并安排库存恢复"))
        elif not complete:
            alerts.append(("head", "待核实", "近7天数据不完整，无法估算可售天数"))
        elif coverage is not None and (coverage < 15 or (arrival_days is not None and arrival_days > coverage)):
            alerts.append(("head", "断货风险", "核对到货衔接，必要时评估加急补货"))
        elif inbound and arrival_days is None:
            alerts.append(("head", "到货待确认", "有在途但缺少有效预计到货日，无法判断衔接"))
    if is_new and qualified:
        if stale or fba is None:
            alerts.append(("second", "达线·库存待核实", "连续7天达线；先核实当前库存及已有补货"))
        elif fba > 0:
            alerts.append(("second", "二次补货提醒", "库存未售完已连续7天达线；核实首批与已有采购后安排补货"))
        else:
            alerts.append(("second", "达线但已断货", "已错过提前补货窗口，核实到货及恢复计划"))
    return [{
        "kind": kind, "status": status, "action": action,
        "sid": str(row.get("sid") or ""), "asin": row.get("asin"),
        "sku": row.get("seller_sku"), "localSku": row.get("local_sku"),
        "name": row.get("local_name") or row.get("item_name") or row.get("asin"),
        "shop": row.get("shop_name"), "operator": row.get("merchandising"),
        "grade": grade, "fba": fba, "daily": values, "dailyOrders": order_values,
        "dailyAverage": round(rate, 2) if rate is not None else None,
        "daysRemaining": round(coverage, 1) if coverage is not None else None,
        "inbound": inbound, "eta": eta.isoformat() if eta else None,
        "arrivalDays": arrival_days, "stale": stale,
        "firstBatchStatus": "首批及是否已二次补货待核实",
        "stockout": outage, "category": category, "costumePriority": costume,
        "suggestedQty": number(row.get("suggested_total_qty")),
        "purchasingQty": number(row.get("purchasing_qty")),
        "restockSnapshotDate": row.get("restock_snapshot_date"),
        "snapshotDate": snapshot_date.isoformat() if snapshot_date else None,
    } for kind, status, action in alerts]


def load_rows(conn, inv, *, sid_filter, operators, operator, shop, today):
    params = {}
    scope = inv._sid_in_clause(sid_filter, params, "pg.sid", "supply_sid")
    scope += " AND pg.merchandising = :supply_operator"
    params["supply_operator"] = operator
    if operators is not None:
        if operator not in operators:
            raise HTTPException(403, "无权查看该运营")
    if shop and shop != "all":
        scope += " AND pg.shop_name = :supply_shop"
        params["supply_shop"] = shop
    
    scope += f" AND EXISTS (SELECT 1 FROM amz_shop_list s WHERE s.sid=pg.sid AND s.Marketing_Team IN ({inv._in_clause(inv.PH_GROUPS, params, 'supply_team')}))"
    snapshot = conn.execute(text(f"SELECT MAX(pg.snapshot_date) FROM {inv.PUHUO_GRADE_SNAPSHOT_TABLE} pg WHERE 1=1 {scope}"), params).scalar()
    params["snapshot"] = snapshot
    rows = [dict(r) for r in conn.execute(text(f"""
        SELECT pg.sid, pg.asin, pg.seller_sku, pg.local_sku, pg.shop_name,
               pg.merchandising, pg.grade, pg.local_name, pg.item_name,
               pg.fba_available, pg.in_transit
        FROM {inv.PUHUO_GRADE_SNAPSHOT_TABLE} pg
        WHERE pg.snapshot_date=:snapshot {scope}
          AND EXISTS (SELECT 1 FROM listing la WHERE la.sid=pg.sid AND la.asin=pg.asin
              AND la.seller_sku=pg.seller_sku AND la.local_sku=pg.local_sku AND la.is_delete='0')
          AND (pg.grade IN ('S','A','NEW') OR pg.grade LIKE '新%' OR pg.fba_available=0)
        ORDER BY pg.id LIMIT 5001
    """), params).mappings()]
    
    
    zero_params = {"today": today, "tomorrow": today+timedelta(days=1), "operator": operator}
    zero_scope = inv._sid_in_clause(sid_filter, zero_params, "s.sid", "zero_sid")
    zero_scope += f" AND s.Marketing_Team IN ({inv._in_clause(inv.PH_GROUPS, zero_params, 'zero_team')})"
    if shop and shop != "all":
        zero_scope += " AND s.Shop_Name=:shop"
        zero_params["shop"] = shop
    zero_rows = conn.execute(text(f"""
        SELECT l.sid,l.asin,l.seller_sku,l.local_sku,l.item_name,l.local_name,
               s.Shop_Name AS shop_name,s.Merchandising AS merchandising,
               '' AS grade,0 AS fba_available,NULL AS in_transit
        FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
        JOIN (
            SELECT h.sid,h.asin,h.msku FROM fba_history h
            JOIN amz_shop_list s ON s.sid=h.sid
            WHERE h.time>=:today AND h.time<:tomorrow
              AND s.Merchandising=:operator {zero_scope}
            GROUP BY h.sid,h.asin,h.msku
            HAVING COUNT(*)=SUM(CASE WHEN h.fba_available REGEXP '^[0-9]+$' THEN 1 ELSE 0 END)
               AND MAX(CAST(h.fba_available AS UNSIGNED))=0
        ) z ON z.sid=l.sid AND z.asin=l.asin AND z.msku=l.seller_sku
        WHERE l.is_delete='0' AND s.Merchandising=:operator {zero_scope}
        LIMIT 5001
    """), zero_params).mappings()
    existing = {(str(r['sid']), r['asin'], r['seller_sku']) for r in rows}
    for row in zero_rows:
        key = (str(row['sid']), row['asin'], row['seller_sku'])
        if key not in existing:
            rows.append({**dict(row), "inventory_date": today})
    if not snapshot and not rows:
        raise HTTPException(503, "该范围没有可用等级或今日断货库存证据，不能判定为无风险")
    if len(rows) > 5000:
        raise HTTPException(503, "候选超过5000条，请选择店铺后重试，未返回截断清单")
    restock_params = {}
    rs = inv._restock_scope_sql(sid_filter, restock_params)
    rs += inv._restock_operator_scope_sql(operators, restock_params)
    restock_params["op"] = operator
    rs += " AND t.operator_name=:op"
    if shop and shop != "all":
        rs += " AND t.shop=:shop"
        restock_params["shop"] = shop
    restock_date = conn.execute(text(f"SELECT MAX(t.snapshot_date) FROM {inv.RESTOCK_SUGGESTION_TABLE} t WHERE 1=1 {rs}"), restock_params).scalar()
    restock = defaultdict(list)
    if restock_date and day(restock_date) in (day(snapshot), today):
        restock_params["rsdate"] = restock_date
        for r in conn.execute(text(f"""
            SELECT t.shop,t.asin,t.seller_sku,t.local_sku,t.inbound_air,t.inbound_sea,
                   t.inbound_air_eta_date,t.inbound_sea_eta_date,t.category,
                   t.suggested_total_qty,t.purchasing_qty,t.inbound_unknown,t.grade AS restock_grade
            FROM {inv.RESTOCK_SUGGESTION_TABLE} t WHERE t.snapshot_date=:rsdate {rs}
        """), restock_params).mappings():
            restock[(r["shop"], r["asin"], r["seller_sku"], r["local_sku"])].append(r)
    daily = defaultdict(dict)
    orders = defaultdict(dict)
    stock = defaultdict(dict)
    keys = list(dict.fromkeys((str(r["sid"]), r["asin"], r["seller_sku"]) for r in rows))
    for offset in range(0, len(keys), 300):
        p = {"start": today-timedelta(days=65), "end": today}
        terms = []
        for i, key in enumerate(keys[offset:offset+300]):
            p.update({f"s{i}": key[0], f"a{i}": key[1], f"k{i}": key[2]})
            terms.append(f"(:s{i},:a{i},:k{i})")
        for r in conn.execute(text(f"""
            SELECT sid,ASIN,MSKU,DATE(order_time) AS day,
                   MAX(CASE WHEN Sales REGEXP '^[0-9]+$' THEN CAST(Sales AS UNSIGNED) ELSE NULL END) AS units,
                   MAX(CASE WHEN Order_volume REGEXP '^[0-9]+$' THEN CAST(Order_volume AS UNSIGNED) ELSE NULL END) AS orders
            FROM sale_all WHERE (sid,ASIN,MSKU) IN ({','.join(terms)})
              AND order_time>=:start AND order_time<:end
            GROUP BY sid,ASIN,MSKU,DATE(order_time)
        """), p).mappings():
            daily[(str(r["sid"]),r["ASIN"],r["MSKU"])][str(r["day"])] = r["units"]
            orders[(str(r["sid"]),r["ASIN"],r["MSKU"])][str(r["day"])] = r["orders"]
    zero_keys = [(str(r["sid"]),r["asin"],r["seller_sku"]) for r in rows if number(r["fba_available"]) == 0]
    for offset in range(0, len(zero_keys), 150):
        p = {"start": today-timedelta(days=35), "end": today}
        terms = []
        for i, key in enumerate(zero_keys[offset:offset+150]):
            p.update({f"s{i}":key[0], f"a{i}":key[1], f"k{i}":key[2]})
            terms.append(f"(:s{i},:a{i},:k{i})")
        for r in conn.execute(text(f"""
            SELECT sid,asin,msku,DATE(time) AS day,
              CASE WHEN SUM(CASE WHEN fba_available REGEXP '^[0-9]+$' THEN 0 ELSE 1 END)>0
                   THEN NULL ELSE MAX(CAST(fba_available AS UNSIGNED)) END AS available
            FROM fba_history WHERE (sid,asin,msku) IN ({','.join(terms)})
              AND time>=:start AND time<:end GROUP BY sid,asin,msku,DATE(time)
        """), p).mappings():
            stock[(str(r["sid"]),r["asin"],r["msku"])][str(r["day"])] = r["available"]
    result = []
    seen = set()
    for r in rows:
        key = (str(r["sid"]),r["asin"],r["seller_sku"])
        if key in seen:
            raise HTTPException(503, "等级快照商品身份重复，请核实后重试")
        seen.add(key)
        matched = restock.get((r["shop_name"],r["asin"],r["seller_sku"],r["local_sku"]), [])
        if r["seller_sku"] and r["local_sku"] and len(matched)==1:
            r.update(matched[0])
            r["restock_snapshot_date"] = str(restock_date)
            if r.get("inventory_date"):
                quantities = [number(r.get(k)) for k in ("inbound_air", "inbound_sea", "inbound_unknown")]
                r["in_transit"] = sum(quantities) if all(q is not None for q in quantities) else None
                r["grade"] = r.get("restock_grade") or ""
        result.extend(classify(r, daily[key], today, r.get("inventory_date", day(snapshot)), orders[key], stock[key]))
    result.sort(key=lambda r: (not r["costumePriority"], r["status"] != "已断货", r["daysRemaining"] if r["daysRemaining"] is not None else 99999, r["shop"] or '', r["sku"] or ''))
    return {"rows": result, "snapshotDate": str(snapshot), "salesStart": (today-timedelta(days=7)).isoformat(), "salesEnd": (today-timedelta(days=1)).isoformat(), "candidateCount": len(rows)}
