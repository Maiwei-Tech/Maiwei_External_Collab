"""店铺只读每日单量表启用清单；销量按本站 SID/ASIN 汇总，不扩大到业务库全部店铺。"""
from datetime import timedelta
from math import isfinite

from sqlalchemy import text

from .growth_coverage import verify_empty_days
from .growth_rules import analyze, periods
from .weekly_jobs import configs
from .weekly_rules import CN_TZ, week_closed
from .weekly_sources import directory, known_days, traffic_auth
from .writer import looks_like_asin


def configured_shops(db, shop=None):
    rows = configs(db)
    if shop is None:
        return rows
    matches = [row for row in rows if row["shop_name"] == shop]
    if len(matches) != 1:
        raise ValueError("店铺不在每日单量表启用清单中")
    return matches


def collect(db, conn, shop, run_date, now, *, deadline=None):
    first, split, end = periods(run_date)
    name = shop["shop_name"]
    route = directory(conn, [name])[name]
    result = {"shop": name, "run_date": run_date.isoformat(), "route": route,
              "alerts": [], "missing_days": [], "invalid_asins": [], "checked_count": 0,
              "source": "每日单量表启用店铺清单；sale_all.Sales，本站点 SID＋ASIN"}
    if route.get("problem") or route.get("market_problem") or route.get("traffic_problem"):
        result["problem"] = route.get("problem") or route.get("market_problem") or route["traffic_problem"]
        return result, None
    rows = conn.execute(text(
        "SELECT /*+ MAX_EXECUTION_TIME(5000) */ ASIN, order_time, SUM(Sales) AS units, "
        "SUM(CASE WHEN Sales IS NULL OR Sales < 0 THEN 1 ELSE 0 END) AS invalid_count "
        "FROM sale_all WHERE sid=:sid AND order_time>=:first AND order_time<:end "
        "GROUP BY ASIN, order_time"
    ), {"sid": str(route["sid"]), "first": first.isoformat(), "end": end.isoformat()}).mappings()
    
    present = set(known_days(db, name, split)) if shop["sales_scope"] == "self" else set()
    daily, invalid = {}, set()
    for row in rows:
        day = str(row["order_time"])[:10]
        present.add(day)
        asin = str(row["ASIN"] or "").strip().upper()
        if not looks_like_asin(asin):
            continue
        value = float(row["units"]) if row["units"] is not None else float("nan")
        if row["invalid_count"] or not isfinite(value) or value < 0:
            invalid.add(asin)
            continue
        daily.setdefault(asin, {})[day] = value
    missing = {(first + timedelta(days=i)).isoformat() for i in range(14)} - present
    local = now.astimezone(CN_TZ)
    ready = (week_closed(now, route["market"], split)
             and not (run_date == local.date() and shop.get("earliest_run_at")
                      and local.strftime("%H:%M") < shop["earliest_run_at"]))
    checks = verify_empty_days(route["sid"], missing, deadline=deadline) if missing and ready else {}
    zero_days = {day for day, check in checks.items() if check["status"] == "zero"}
    missing -= zero_days
    if not ready:
        missing.add((end - timedelta(days=1)).isoformat())
    result.update(missing_days=sorted(missing), verified_zero_days=sorted(zero_days),
                  coverage_checks=checks, invalid_asins=sorted(invalid), checked_count=len(daily))
    if missing:
        not_synced = {day for day, check in checks.items() if check["status"] == "not_synced"}
        problems = []
        if not_synced:
            problems.append("领星有销量但本地无记录：" + "、".join(sorted(not_synced)))
        if missing - not_synced:
            problems.append("销量日期尚未核实：" + "、".join(sorted(missing - not_synced)))
        result["problem"] = "；".join(problems) + "，本店暂不判断翻倍"
    result["alerts"] = analyze(daily, run_date, missing=missing, invalid=invalid)
    auth = traffic_auth(conn, name, route["marketplace_id"]) if result["alerts"] else None
    return result, auth
