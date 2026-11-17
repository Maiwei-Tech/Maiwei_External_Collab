"""Bounded source reads; never DDL, backfills, queue workers or external writes."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import bindparam, text

from perf_cache import TTLCache
from .calendar import market_calendar, relevant_events, site_code
from .forecast import forecast_units
from .origins import build_origins

CACHE = TTLCache(ttl=600, max_entries=40)


CATEGORY_LABELS = {
    "fashion": "服饰鞋包", "mode": "服饰鞋包", "moda": "服饰鞋包",
    "clothing, shoes & accessories": "服饰鞋包", "clothing, shoes & jewelry": "服饰鞋包",
    "toys & games": "玩具与游戏", "spielzeug": "玩具与游戏", "jeux et jouets": "玩具与游戏",
    "pet supplies": "宠物用品", "home & kitchen": "家居与厨房", "kitchen & dining": "厨房与餐桌",
    "sports & outdoors": "运动户外", "office products": "办公用品", "beauty & personal care": "美妆个护",
}


def _rows(conn, sql: str, params: dict, expanding: tuple[str, ...] = ()) -> list[dict]:
    statement = text(sql)
    for name in expanding:
        statement = statement.bindparams(bindparam(name, expanding=True))
    return [dict(row) for row in conn.execute(statement, params).mappings()]


def load_shops(conn, allowed: list[str] | None) -> list[dict]:
    if allowed == []:
        return []
    from mwkj2_api.inventory_router import JP_GROUPS, PH_REPORTING_GROUPS
    condition = " AND sid IN :sids" if allowed is not None else ""
    rows = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid, Shop_Name AS name,
        Store_status AS status, Marketing_Team AS team, Merchandising AS operator,
        Currency AS currency FROM amz_shop_list WHERE sid IS NOT NULL""" + condition,
        {"sids": [str(sid) for sid in allowed]} if allowed is not None else {},
        ("sids",) if allowed is not None else ())
    result = {}
    for row in rows:
        row["sid"] = str(row["sid"])
        row["name"] = str(row["name"] or "").strip()
        if not row["name"]:
            continue
        row["site"] = site_code(row["name"])
        row["business"] = "jp" if row["team"] in JP_GROUPS else "ph" if row["team"] in PH_REPORTING_GROUPS else "unknown"
        result[row["sid"]] = row
    return sorted(result.values(), key=lambda row: row["name"])


def select_shops(shops: list[dict], *, site="all", business="all", team="all") -> list[dict]:
    return [shop for shop in shops if (site == "all" or shop["site"] == site)
            and (business == "all" or shop["business"] == business)
            and (team == "all" or shop["team"] == team)]


def _rates(conn, start: date, end: date) -> dict:
    rows = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ year, month, currency_code, rate_to_cny
        FROM monthly_exchange_rate WHERE year BETWEEN :first_year AND :last_year""",
        {"first_year": start.year, "last_year": end.year})
    return {(int(row["year"]), int(row["month"]), str(row["currency_code"]).upper()):
            float(row["rate_to_cny"]) for row in rows if row["rate_to_cny"] is not None and float(row["rate_to_cny"]) > 0}


def money_cny(row: dict, amount_key: str, rates: dict) -> float | None:
    if row.get(amount_key) is None:
        return None
    currency = str(row.get("currency") or "").strip().upper()
    rate = 1.0 if currency == "CNY" else rates.get((int(row["year"]), int(row["month"]), currency))
    return float(row[amount_key]) * rate if rate is not None else None


def _total(values) -> float | None:
    items = list(values)
    return round(sum(items), 2) if items and all(value is not None for value in items) else None


def load_overview(conn, shops: list[dict], as_of: date, days: int) -> dict:
    if not shops:
        return {"asOf": as_of.isoformat(), "shops": [], "trend": [], "summary": {}, "warnings": []}
    sids = sorted(shop["sid"] for shop in shops)
    current_start = as_of - timedelta(days=days - 1)
    prior_start = current_start - timedelta(days=days)
    start = min(prior_start, as_of - timedelta(days=83))
    params = {"sids": sids, "start": start, "end": as_of + timedelta(days=1),
              "current_start": current_start}
    sales = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, DATE(order_time) AS day,
        YEAR(order_time) AS year, MONTH(order_time) AS month, currency,
        SUM(Sales) AS units, SUM(Revenue) AS revenue
        FROM sale_all WHERE sid IN :sids AND order_time >= :start AND order_time < :end
        GROUP BY sid, DATE(order_time), YEAR(order_time), MONTH(order_time), currency""", params, ("sids",))
    profits = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, YEAR(datetime) AS year,
        MONTH(datetime) AS month, Currency AS currency, SUM(Gross_profit) AS profit
        FROM margin WHERE sid IN :int_sids AND datetime >= :current_start AND datetime < :end
          AND (is_parent IS NULL OR is_parent = 0)
        GROUP BY sid, YEAR(datetime), MONTH(datetime), Currency""",
        {**params, "int_sids": [int(sid) for sid in sids if sid.isdigit()]}, ("int_sids",))
    counts = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, COUNT(*) AS offers,
        COUNT(DISTINCT NULLIF(TRIM(local_sku), '')) AS products,
        SUM(CASE WHEN local_sku IS NULL OR TRIM(local_sku) = '' THEN 1 ELSE 0 END) AS unbound
        FROM listing WHERE sid IN :sids AND status = 1 AND is_delete = 0
          AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)
        GROUP BY sid WITH ROLLUP""", {"sids": sids}, ("sids",))
    categories = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid,
        COALESCE(NULLIF(TRIM(seller_category), ''), '未分类') AS category, COUNT(*) AS offers
        FROM listing WHERE sid IN :sids AND status = 1 AND is_delete = 0
          AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)
        GROUP BY sid, category""", {"sids": sids}, ("sids",))
    category_totals = defaultdict(int)
    category_sources = defaultdict(set)
    for row in categories:
        original = row["category"]
        label = CATEGORY_LABELS.get(original.casefold(), original)
        category_sources[label].add(original)
        row["category"] = label
        category_totals[label] += int(row["offers"])
    top_categories = sorted(category_totals, key=lambda key: (-category_totals[key], key))[:8]
    cells = {str(shop["sid"]): {} for shop in shops}
    for row in categories:
        if row["category"] in top_categories:
            cell = cells[str(row["sid"])]
            cell[row["category"]] = cell.get(row["category"], 0) + int(row["offers"])
    rates = _rates(conn, start, as_of)
    return {**assemble_overview(shops, sales, profits, counts, rates, as_of, days),
            "matrix": {"categories": top_categories, "cells": cells, "metric": "当前在售链接数",
                       "sources": {k: sorted(v) for k, v in category_sources.items()}}}


def assemble_overview(shops, sales, profits, counts, rates, as_of: date, days: int) -> dict:
    current_start = as_of - timedelta(days=days - 1)
    prior_start = current_start - timedelta(days=days)
    by_sid = defaultdict(list)
    profit_by_sid = defaultdict(list)
    
    daily = defaultdict(lambda: {"units": [], "revenue": []})
    warnings = set()
    for row in sales:
        sid, day = str(row["sid"]), str(row["day"])[:10]
        daily[(sid, day)]["units"].append(float(row["units"]) if row["units"] is not None else None)
        value = money_cny(row, "revenue", rates)
        daily[(sid, day)]["revenue"].append(value)
        if value is None:
            warnings.add("部分销售额缺少原币或当月汇率；相关合计显示未知，不按汇率1处理。")
    for (sid, day), value in sorted(daily.items()):
        by_sid[sid].append({"day": day, "units": _total(value["units"]), "revenueCny": _total(value["revenue"])})
    for row in profits:
        value = money_cny(row, "profit", rates)
        profit_by_sid[str(row["sid"])].append(value)
        if value is None:
            warnings.add("部分毛利缺少原币或当月汇率；相关毛利显示未知。")
    count_map = {str(row["sid"]): row for row in counts if row["sid"] is not None}
    total_count = next((row for row in counts if row["sid"] is None), {})
    result = []
    trend = defaultdict(dict)
    for shop in shops:
        sid = shop["sid"]
        points = by_sid[sid]
        current = [point for point in points if current_start.isoformat() <= point["day"] <= as_of.isoformat()]
        prior = [point for point in points if prior_start.isoformat() <= point["day"] < current_start.isoformat()]
        units = _total(point["units"] for point in current)
        previous_units = _total(point["units"] for point in prior)
        complete = len(current) == days and len(prior) == days
        growth = units / previous_units - 1 if complete and previous_units and units is not None else None
        counter = count_map.get(sid, {})
        latest = max((point["day"] for point in points), default=None)
        result.append({**shop, "offers": int(counter.get("offers") or 0),
                       "products": int(counter.get("products") or 0), "unbound": int(counter.get("unbound") or 0),
                       "units": units, "revenueCny": _total(point["revenueCny"] for point in current),
                       "profitCny": _total(profit_by_sid.get(sid, [])), "growth": growth,
                       "observedDays": len(current), "periodDays": days, "latestSalesDay": latest,
                       "history": current,
                       "forecast": forecast_units(points, as_of),
                       "context": market_calendar(shop["site"], as_of)["context"]})
        for point in current:
            trend[point["day"]][sid] = point
    trend_rows = []
    cohort = {shop["sid"] for shop in result if shop["observedDays"] == days}
    for index in range(days):
        day = (current_start + timedelta(days=index)).isoformat()
        observed = {sid: row for sid, row in trend.get(day, {}).items() if sid in cohort}
        complete = bool(cohort) and len(observed) == len(cohort)
        trend_rows.append({"day": day, "units": _total(row["units"] for row in observed.values()) if complete else None,
                           "revenueCny": _total(row["revenueCny"] for row in observed.values()) if complete else None,
                           "reportingShops": len(observed), "expectedShops": len(cohort)})
    return {"asOf": as_of.isoformat(), "periodStart": current_start.isoformat(), "periodDays": days,
            "shops": result, "trend": trend_rows, "trendCoverage": {"cohortShops": len(cohort), "visibleShops": len(shops)},
            "summary": {"shops": len(shops), "normalShops": sum(shop.get("status") == "正常" for shop in shops),
                        "listedShops": sum(shop['offers'] > 0 for shop in result),
                        "lossShops": sum(shop['profitCny'] is not None and shop['profitCny'] < 0 for shop in result),
                        "growthComparableShops": sum(shop['growth'] is not None for shop in result),
                        "products": int(total_count.get("products") or 0),
                        "offers": int(total_count.get("offers") or 0),
                        "unboundOffers": int(total_count.get("unbound") or 0),
                        "salesReportingShops": sum(shop["observedDays"] > 0 for shop in result),
                        "profitReportingShops": sum(shop["sid"] in profit_by_sid for shop in result),
                        "revenueCny": _total(shop["revenueCny"] for shop in result if shop["observedDays"] > 0),
                        "profitCny": _total(_total(values) for values in profit_by_sid.values()),
                        "units": _total(shop["units"] for shop in result if shop["observedDays"] > 0)},
            "warnings": sorted(warnings) + ["销售额/毛利为已收到记录的合计；有记录不代表源系统整批同步已完成。",
                "缺失日不补零；环比要求两段逐日都有记录。新品、稀疏店铺暂不预测。",
                "公司趋势固定使用当前窗口逐日都有记录的同一批店铺；范围外店铺不按零销量补入。",
                "产品按已绑定本地SKU去重，链接按当前非父体Listing计数；未绑定SKU单列。",
                "毛利沿用领星Gross_profit并按月换算CNY，成本可能后续回补，未重复扣广告。",
                "店铺归属使用当前通讯录映射，未据此改写历史人员绩效；共享FBA库存不跨店相加。"]}


def load_products(conn, sid: str, as_of: date, page: int, search: str) -> dict:
    params: dict[str, Any] = {"sid": sid, "int_sid": int(sid), "start": as_of - timedelta(days=27),
                              "end": as_of + timedelta(days=1), "offset": (page - 1) * 50}
    search_condition = ""
    if search:
        params["search"] = "%" + search.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        search_condition = " AND (local_sku LIKE :search ESCAPE '!' OR asin LIKE :search ESCAPE '!' OR item_name LIKE :search ESCAPE '!')"
    condition = """ FROM listing WHERE sid = :sid AND status = 1 AND is_delete = 0
        AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)""" + search_condition
    count = conn.execute(text("SELECT /*+ MAX_EXECUTION_TIME(5000) */ COUNT(*)" + condition), params).scalar()
    offers = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ listing_id, sid, asin,
        seller_sku, local_sku, item_name AS name, small_image_url AS image,
        seller_category AS category, currency_code AS currency, price, afn_fulfillable_quantity AS inventory,
        listing_update_date AS listingUpdatedAt""" + condition + " ORDER BY listing_id LIMIT 50 OFFSET :offset", params)
    asins = sorted({str(offer["asin"]) for offer in offers if offer.get("asin")})
    sales = []
    profits = []
    if asins:
        sales = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ ASIN AS asin, MSKU AS seller_sku,
            YEAR(order_time) AS year, MONTH(order_time) AS month, currency, SUM(Sales) AS units, SUM(Revenue) AS revenue
            FROM sale_all WHERE sid = :str_sid AND order_time >= :start AND order_time < :end AND ASIN IN :asins
            GROUP BY ASIN, MSKU, YEAR(order_time), MONTH(order_time), currency""",
            {**params, "str_sid": sid, "asins": asins}, ("asins",))
        profits = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ ASIN AS asin, seller_sku,
            YEAR(datetime) AS year, MONTH(datetime) AS month, Currency AS currency, SUM(Gross_profit) AS profit
            FROM margin WHERE sid = :int_sid AND datetime >= :start AND datetime < :end AND ASIN IN :asins
            AND (is_parent IS NULL OR is_parent = 0)
            GROUP BY ASIN, seller_sku, YEAR(datetime), MONTH(datetime), Currency""", {**params, "asins": asins}, ("asins",))
    rates = _rates(conn, params["start"], as_of)
    by_offer, profit_by_offer = defaultdict(list), defaultdict(list)
    for row in sales:
        by_offer[(str(row["asin"]).casefold(), str(row["seller_sku"]).casefold())].append(row)
    for row in profits:
        profit_by_offer[(str(row["asin"]).casefold(), str(row["seller_sku"]).casefold())].append(row)
    for offer in offers:
        key = (str(offer["asin"]).casefold(), str(offer["seller_sku"]).casefold())
        matched = by_offer[key]
        offer["units28"] = _total(float(row["units"]) if row["units"] is not None else None for row in matched)
        offer["revenueCny"] = _total(money_cny(row, "revenue", rates) for row in matched)
        offer["profitCny"] = _total(money_cny(row, "profit", rates) for row in profit_by_offer[key])
    return {"sid": sid, "asOf": as_of.isoformat(), "page": page, "pageSize": 50,
            "total": int(count or 0), "products": offers}


def planning_opportunities(products: list[dict], calendar: dict) -> list[dict]:
    """Explainable content/calendar candidates, explicitly not a learned causal ranking."""
    result = []
    for product in products:
        for event in relevant_events(product.get("name") or "", product.get("category") or "", calendar["events"]):
            result.append({"sku": product.get("local_sku"), "asin": product.get("asin"),
                           "name": product.get("name"), "event": event["title"], "eventDate": event["date"],
                           "prepareBy": event["prepareBy"], "status": event["planningStatus"],
                           "basis": "品名/品类命中节日关键词，需人工核实适配性",
                           "units28": product.get("units28"), "profitCny": product.get("profitCny"),
                           "risk": "未验证节日增量需求，未自动增加采购量；" + (
                               "当前毛利非正，先复核盈利条件。" if product.get("profitCny") is not None and product["profitCny"] <= 0
                               else "需核对到货、广告、退货及库存。")})
    return sorted(result, key=lambda row: (row["eventDate"], row["sku"] or ""))


def cross_shop(conn, shops: list[dict], sku: str) -> dict:
    if not shops:
        return {"sku": sku, "offers": []}
    sids = [shop["sid"] for shop in shops]
    rows = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ sid, asin, seller_sku,
        local_sku, status, listing_update_date AS updatedAt, thirty_volume AS cachedUnits30
        FROM listing WHERE local_sku = :sku AND sid IN :sids AND is_delete = 0
        AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)
        ORDER BY sid, asin, seller_sku LIMIT 501""", {"sku": sku, "sids": sids}, ("sids",))
    names = {shop["sid"]: shop for shop in shops}
    return {"sku": sku, "offers": [{**row, "shop": names[str(row["sid"])]["name"],
            "site": names[str(row["sid"])]["site"]} for row in rows[:500]],
            "truncated": len(rows) > 500,
            "note": "仅当前账号可见店铺；近30天销量来自Listing缓存，按行更新时间核对；缺少链接不代表不适合。"}


def load_origins(conn, shops: list[dict], today: date) -> dict:
    rows = []
    if shops:
        rows = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ sid, local_sku,
            local_name, item_name AS name FROM listing WHERE sid IN :sids
            AND status = 1 AND is_delete = 0 AND NULLIF(TRIM(local_sku), '') IS NOT NULL
            AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)
            ORDER BY listing_id LIMIT 20001""", {"sids": [shop["sid"] for shop in shops]}, ("sids",))
    return build_origins(rows[:20000], [shop["site"] for shop in shops], today, truncated=len(rows) > 20000)
