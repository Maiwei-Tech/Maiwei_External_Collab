"""Read-only opening-month report; callers supply both database connections.

No scheduler, notification, cache mutation or database writes are performed here.
Roster ownership is current ownership, as in the operator scorecard. Source rows
prove value availability, not day-by-day synchronization completeness.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import groupby

from sqlalchemy import text


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10]) if value else None


def _number(value):
    return round(float(value), 2)


def _change(current, previous, *, profit):
    if current is None or previous is None:
        return {"text": "数据待核实", "tone": "unknown", "delta": None, "rate": None}
    delta = round(current - previous, 2)
    tone = "good" if delta > 0 else "bad" if delta < 0 else "neutral"
    result = {"tone": tone, "delta": delta, "rate": None}
    if profit and (previous < 0 or current < 0):
        label = ("扭亏" if current >= 0 else "转亏") if (current >= 0) != (previous >= 0) else (
            "减亏" if delta > 0 else "增亏" if delta < 0 else "亏损持平")
        result["text"] = f"{label} ¥{abs(delta):,.2f}" if delta else label
    elif previous > 0:
        rate = delta / previous
        result.update(rate=round(rate, 4), text=f"{rate:+.1%}" if delta else "持平")
    elif not delta:
        result["text"] = "持平"
    elif profit:
        result["text"] = f"新增盈利 ¥{delta:,.2f}"
    else:
        result["text"] = f"新增 {delta:g} 件" if delta > 0 else f"减少 {abs(delta):g} 件"
    return result


def _window_values(window):
    rows = int(window.get("rows") or 0)
    profit_ok = rows > 0 and window.get("profit_rows") == rows and window.get("rate_rows") == rows
    sales_ok = rows > 0 and window.get("sales_rows") == rows
    return (
        _number(window["profit"]) if profit_ok else None,
        _number(window["sales"]) if sales_ok else None,
    )


def _daily_values(values):
    rows = int(values.get("rows") or 0)
    shops = int(values.get("shops") or 0)
    covered = int(values.get("shops_with_rows") or 0)
    complete = rows > 0 and shops > 0 and covered == shops
    revenue_ok = complete and values.get("revenue_rows") == rows and values.get("rate_rows") == rows
    units_ok = complete and values.get("units_rows") == rows
    return {
        "revenue_usd": _number(values["revenue_usd"]) if revenue_ok else None,
        "units": int(values["units"]) if units_ok else None,
        "source_rows": rows, "shop_count": shops, "shops_with_rows": covered,
    }


def build_report(operators, metrics, *, as_of, today, daily=None, monthly=None):
    """Rank source-month gross profit; rolling windows are supporting metrics.

    metrics[name][recent|previous] contains profit, sales, rows, profit_rows,
    sales_rows and rate_rows. Every source row must have a valid value/rate.
    monthly maps current operator names to CNY profit or None when unverified.
    Neither rolling-window availability nor daily sales determines the ranking.
    """
    as_of = _date(as_of)
    ranking_end = today - timedelta(days=1)
    ranking_start = ranking_end.replace(day=1)
    ranked, observers = [], []
    for operator in operators:
        name = operator["name"]
        start = _date(operator.get("sell_start"))
        metric = metrics.get(name, {})
        month_profit = (monthly or {}).get(name)
        recent_profit, recent_sales = _window_values(metric.get("recent", {}))
        previous_profit, previous_sales = _window_values(metric.get("previous", {}))
        reason = None
        if not start or start > ranking_end:
            reason = "未开售或开售日期待核实"
        elif month_profit is None:
            reason = "本月利润或汇率待核实"
        row = {
            "name": name, "sell_start": start.isoformat() if start else None,
            "month": start.strftime("%Y-%m") if start else None,
            "rank": None, "bottom": False,
            "profit_month": month_profit,
            "profit_recent": recent_profit, "profit_previous": previous_profit,
            "sales_recent": recent_sales, "sales_previous": previous_sales,
            "profit_change": _change(recent_profit, previous_profit, profit=True),
            "sales_change": _change(recent_sales, previous_sales, profit=False),
            "daily": _daily_values((daily or {}).get(name, {})),
            "status": "observing" if reason else "ranked", "reason": reason,
        }
        if start and as_of and (as_of - start).days + 1 < 14:
            for key in ("profit_change", "sales_change"):
                row[key] = {"text": "未满14天", "tone": "unknown", "delta": None, "rate": None}
        if reason:
            observers.append(row)
        else:
            ranked.append(row)

    groups = []
    for month, items in groupby(sorted(ranked, key=lambda row: row["month"]), key=lambda row: row["month"]):
        rows = sorted(items, key=lambda row: (-row["profit_month"], row["name"]))
        values = [row["profit_month"] for row in rows]
        distinct = len(set(values)) > 1
        for row in rows:
            row["rank"] = 1 + sum(value > row["profit_month"] for value in values)
            row["bottom"] = distinct and row["profit_month"] == min(values)
        groups.append({"month": month, "rows": rows})
    observers.sort(key=lambda row: (row["month"] or "9999", row["name"]))
    daily_rows = [row["daily"] for row in ranked + observers]
    daily_summary = {"date": as_of.isoformat() if as_of else None, "total_people": len(operators)}
    for field, label in (("revenue_usd", "revenue"), ("units", "units")):
        known = [row[field] for row in daily_rows if row[field] is not None]
        subtotal = None
        if known:
            subtotal = _number(sum(Decimal(str(value)) for value in known)) if field == "revenue_usd" else sum(known)
        daily_summary[field] = subtotal if daily_rows and len(known) == len(daily_rows) else None
        daily_summary[f"known_{field}"] = subtotal
        daily_summary[f"{label}_unknown_people"] = len(daily_rows) - len(known)
    return {
        "as_of": as_of.isoformat() if as_of else None,
        "ranking_metric": "profit_month",
        "ranking_start": ranking_start.isoformat(),
        "ranking_end": ranking_end.isoformat(),
        "recent_start": (as_of - timedelta(days=6)).isoformat() if as_of else None,
        "recent_end": as_of.isoformat() if as_of else None,
        "previous_start": (as_of - timedelta(days=13)).isoformat() if as_of else None,
        "previous_end": (as_of - timedelta(days=7)).isoformat() if as_of else None,
        "groups": groups, "observers": observers,
        "daily": daily_summary,
        "totals": {"total": len(operators), "ranked": len(ranked), "observing": len(observers),
                   "groups": len(groups), "bottom": sum(row["bottom"] for row in ranked)},
    }


def _collect_monthly_profit(business_conn, names, today):
    """Match the dashboard's PH Gross_profit and current-owner aggregation.

    Unlike the page's historical fallback, absent/conflicting monthly FX or
    invalid facts remain unknown. The existing currency converter is reused
    only after validating its source-month rate, so it cannot invent a value.
    Inactive shops still contribute, as on /profit-by-group; the scorecard
    roster limits people, not the stores contributing to their monthly profit.
    """
    from mwkj2_api import index_bi_router as bi

    end = today - timedelta(days=1)
    params = {"month_start": end.replace(day=1), "month_end": end + timedelta(days=1),
              "fx_year": end.year, "fx_month": end.month,
              "numeric_pattern": r"^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)$"}
    teams = bi._in_clause(bi.PH_REPORTING_GROUPS, params, "month_team")
    people = bi._in_clause(names, params, "month_operator")
    name_sql = "TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), ''))"
    valid_profit = "TRIM(CAST(m.Gross_profit AS CHAR)) REGEXP :numeric_pattern"
    records = business_conn.execute(text(f"""
        SELECT {name_sql} AS operator_name, m.Currency AS currency,
               COUNT(*) AS source_rows,
               SUM(CASE WHEN {valid_profit} THEN 1 ELSE 0 END) AS profit_rows,
               SUM(m.Gross_profit) AS profit
        FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
        WHERE m.datetime >= :month_start AND m.datetime < :month_end
          AND m.`group` IN ({teams}) AND {name_sql} IN ({people})
        GROUP BY {name_sql}, m.Currency
    """), params).mappings().all()
    rates = business_conn.execute(text("""
        SELECT currency_code,
               CASE WHEN COUNT(rate_to_cny) = COUNT(*) AND MIN(rate_to_cny) = MAX(rate_to_cny)
                    THEN MAX(rate_to_cny) ELSE NULL END AS rate_to_cny
        FROM monthly_exchange_rate
        WHERE year = :fx_year AND month = :fx_month
        GROUP BY currency_code
    """), params).mappings().all()
    month_rates = {row["currency_code"]: {"cny": float(row["rate_to_cny"])}
                   for row in rates if row["rate_to_cny"] is not None and row["rate_to_cny"] > 0}
    rate_map = {end.year: {end.month: month_rates}}
    values, invalid = {}, set()
    for record in records:
        name = record["operator_name"]
        currency = record["currency"] or "CNY"
        if record["source_rows"] != record["profit_rows"] or (
            currency not in ("CNY", "RMB") and currency not in month_rates
        ):
            invalid.add(name)
            continue
        values[name] = values.get(name, 0) + bi._convert_currency(
            record["profit"], currency, "CNY", rate_map, end.year, end.month)
    return {name: bi._round2(values[name]) if name in values and name not in invalid else None
            for name in names}


def _collect_daily(business_conn, sid_to_op, as_of, sid_sql, sid_params):
    """One bounded day, current owners, units and USD revenue (not order count).

    Exchange rates use the source month, with duplicate equal rates collapsed.
    Absent shop rows remain unknown; this source has no sync-completion marker.
    """
    params = {**sid_params, "daily_start": as_of, "daily_end": as_of + timedelta(days=1),
              "fx_year": as_of.year, "fx_month": as_of.month,
              "money_pattern": r"^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)$",
              "units_pattern": r"^[0-9]+([.]0+)?$"}
    valid_revenue = "TRIM(CAST(sa.Revenue AS CHAR)) REGEXP :money_pattern"
    valid_units = "TRIM(CAST(sa.Sales AS CHAR)) REGEXP :units_pattern"
    rate = "CASE WHEN UPPER(TRIM(sa.currency)) = 'USD' THEN 1 ELSE er.rate_to_usd END"
    valid_rate = f"({rate}) IS NOT NULL AND ({rate}) > 0"
    records = business_conn.execute(text(f"""
        SELECT sa.sid, COUNT(*) AS source_rows,
               SUM(CASE WHEN {valid_revenue} THEN 1 ELSE 0 END) AS revenue_rows,
               SUM(CASE WHEN {valid_units} THEN 1 ELSE 0 END) AS units_rows,
               SUM(CASE WHEN {valid_rate} THEN 1 ELSE 0 END) AS rate_rows,
               SUM(CASE WHEN {valid_revenue} AND {valid_rate}
                        THEN CAST(sa.Revenue AS DECIMAL(18,4)) * ({rate}) ELSE 0 END) AS revenue_usd,
               SUM(CASE WHEN {valid_units} THEN CAST(sa.Sales AS DECIMAL(18,4)) ELSE 0 END) AS units
        FROM sale_all sa
        LEFT JOIN (
            SELECT UPPER(TRIM(currency_code)) AS currency_code,
                   CASE WHEN COUNT(rate_to_usd) = COUNT(*) AND MIN(rate_to_usd) = MAX(rate_to_usd)
                        THEN MAX(rate_to_usd) ELSE NULL END AS rate_to_usd
            FROM monthly_exchange_rate
            WHERE year = :fx_year AND month = :fx_month
            GROUP BY UPPER(TRIM(currency_code))
        ) er ON er.currency_code = UPPER(TRIM(sa.currency))
        WHERE sa.sid IN ({sid_sql}) AND sa.order_time >= :daily_start AND sa.order_time < :daily_end
        GROUP BY sa.sid
    """), params).mappings().all()
    values = {}
    for name in sid_to_op.values():
        item = values.setdefault(name, {"shops": 0, "shops_with_rows": 0, "rows": 0,
                                      "revenue_rows": 0, "units_rows": 0, "rate_rows": 0,
                                      "revenue_usd": Decimal(0), "units": Decimal(0)})
        item["shops"] += 1
    for record in records:
        item = values[sid_to_op[str(record["sid"])]]
        item["shops_with_rows"] += 1
        item["rows"] += int(record["source_rows"])
        for field in ("revenue_rows", "units_rows", "rate_rows"):
            item[field] += int(record[field] or 0)
        for field in ("revenue_usd", "units"):
            item[field] += Decimal(str(record[field] or 0))
    return values


def collect_report(business_conn, portal_session, today):
    """Collect the full scorecard roster; authorization belongs to the caller.

    Only SELECT statements use the caller's connections. No whole-scorecard
    calculation, global engine, production cache or notification is invoked.
    """
    from mwkj2_api import inventory_router as policy

    params = {}
    teams = policy._in_clause(policy.PH_REPORTING_GROUPS, params, "cohort_team")
    roster = business_conn.execute(text(f"""
        SELECT s.sid, s.Shop_Name AS shop_name,
               TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name
        FROM amz_shop_list s
        WHERE s.Marketing_Team IN ({teams})
          AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
    """), params).mappings().all()
    roster = [row for row in roster if row["operator_name"]
              and row["operator_name"] not in policy.OPERATOR_SCORECARD_EXCLUDED_NAMES]
    if not roster:
        return build_report([], {}, as_of=None, today=today)

    hires = {}
    for row in business_conn.execute(text("SELECT `姓名`, `入职日期` FROM user_ids WHERE `入职日期` IS NOT NULL")).mappings():
        name = str(row["姓名"] or "").split("|", 1)[0].strip()
        if name and name not in hires:
            hires[name] = _date(row["入职日期"])
    sid_to_op = {str(row["sid"]): row["operator_name"] for row in roster if row["sid"] is not None}
    if not sid_to_op:
        return build_report([{"name": name, "sell_start": None}
                             for name in sorted({row["operator_name"] for row in roster})],
                            {}, as_of=None, today=today)
    sid_params = {}
    sid_sql = policy._in_clause(sorted(sid_to_op), sid_params, "cohort_sid")
    available, known = policy._first_available_snapshot_rows(portal_session, sorted(sid_to_op))
    available.update(policy._fba_first_available_for_sids(business_conn, [sid for sid in sid_to_op if sid not in known]))
    first = {}
    for row in roster:
        name = row["operator_name"]
        first[name] = policy._merge_first_available_for_operator(
            first.get(name), name, row["shop_name"] or "", available.get(str(row["sid"])))
    operators = []
    for name in sorted({row["operator_name"] for row in roster}):
        first_date = _date(first.get(name))
        sell_start = max(first_date, hires[name]) if first_date and hires.get(name) else first_date
        operators.append({"name": name, "sell_start": sell_start})

    monthly = _collect_monthly_profit(business_conn, [row["name"] for row in operators], today)
    
    
    
    latest = business_conn.execute(text(f"""
        SELECT MAX(datetime) AS latest FROM margin
        WHERE sid IN ({sid_sql}) AND datetime >= :freshness_start AND datetime < :today
    """), {**sid_params, "freshness_start": today - timedelta(days=14), "today": today}).mappings().first()
    latest_date = _date(latest["latest"]) if latest else None
    if latest_date is None or not sid_to_op:
        return build_report(operators, {}, as_of=None, today=today, monthly=monthly)
    as_of = min(latest_date, today - timedelta(days=1))
    sid_params.update(start=as_of - timedelta(days=13), recent_start=as_of - timedelta(days=6),
                      end=as_of + timedelta(days=1), numeric_pattern=r"^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)$")
    valid_profit = "TRIM(CAST(m.Gross_profit AS CHAR)) REGEXP :numeric_pattern"
    valid_sales = "TRIM(CAST(m.volume AS CHAR)) REGEXP :numeric_pattern"
    valid_rate = "er.rate_to_cny IS NOT NULL AND er.rate_to_cny > 0"
    records = business_conn.execute(text(f"""
        SELECT m.sid, CASE WHEN m.datetime >= :recent_start THEN 'recent' ELSE 'previous' END AS period,
               COUNT(*) AS source_rows,
               SUM(CASE WHEN {valid_profit} THEN 1 ELSE 0 END) AS profit_rows,
               SUM(CASE WHEN {valid_sales} THEN 1 ELSE 0 END) AS sales_rows,
               SUM(CASE WHEN {valid_rate} THEN 1 ELSE 0 END) AS rate_rows,
               SUM(CASE WHEN {valid_profit} AND {valid_rate}
                        THEN CAST(m.Gross_profit AS DECIMAL(18,4)) * er.rate_to_cny ELSE 0 END) AS profit,
               SUM(CASE WHEN {valid_sales} THEN CAST(m.volume AS DECIMAL(18,4)) ELSE 0 END) AS sales
        FROM margin m
        LEFT JOIN (
            SELECT r.currency_code,
                   CASE WHEN COUNT(r.rate_to_cny) = COUNT(*) AND MIN(r.rate_to_cny) = MAX(r.rate_to_cny)
                        THEN MAX(r.rate_to_cny) ELSE NULL END AS rate_to_cny
            FROM monthly_exchange_rate r
            JOIN (SELECT currency_code, MAX(year * 100 + month) AS ym
                  FROM monthly_exchange_rate GROUP BY currency_code) latest
              ON latest.currency_code = r.currency_code AND latest.ym = r.year * 100 + r.month
            GROUP BY r.currency_code
        ) er ON er.currency_code = m.Currency
        WHERE m.sid IN ({sid_sql}) AND m.datetime >= :start AND m.datetime < :end
        GROUP BY m.sid, CASE WHEN m.datetime >= :recent_start THEN 'recent' ELSE 'previous' END
    """), sid_params).mappings().all()
    metrics = {}
    for record in records:
        name = sid_to_op[str(record["sid"])]
        values = metrics.setdefault(name, {}).setdefault(record["period"], {
            "rows": 0, "profit_rows": 0, "sales_rows": 0, "rate_rows": 0,
            "profit": Decimal(0), "sales": Decimal(0),
        })
        values["rows"] += int(record["source_rows"])
        for field in ("profit_rows", "sales_rows", "rate_rows"):
            values[field] += int(record[field] or 0)
        for field in ("profit", "sales"):
            values[field] += Decimal(str(record[field] or 0))
    daily = _collect_daily(business_conn, sid_to_op, as_of, sid_sql, sid_params)
    return build_report(operators, metrics, as_of=as_of, today=today, daily=daily, monthly=monthly)
