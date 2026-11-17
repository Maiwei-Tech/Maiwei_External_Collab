"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, timedelta
from calendar import monthrange
from typing import List, Dict, Any, Optional, Tuple

from sqlalchemy import text



from restock_board.queries import translate_portal_names_to_sids  # noqa: F401



from amz_ads_overview.queries import team_bucket, JP_GROUPS, PH_GROUPS  # noqa: F401






_DEFAULT_USD_RATE = 1.0
_DEFAULT_CNY_RATE = 7.14


_EXCLUDE_TEAM = "迈为"




def _to_float(v: Any) -> float:
    """varchar / Decimal / None → float,空串 / 不可解析 → 0.0"""
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _to_int(v: Any) -> int:
    return int(_to_float(v))


def _safe(a: Any, x: Any) -> float:
    """a/x if x>0 else 0(对齐 mwkj2 `safe`)。"""
    af, xf = _to_float(a), _to_float(x)
    return af / xf if xf > 0 else 0.0


def _growth(curr: float, prev: float) -> Optional[float]:
    """环比 %:prev<=0 → None(前端不展示徽章,对齐 mwkj2 changePct)。"""
    if prev is None or prev <= 0:
        return None
    return round((curr - prev) / prev * 100, 1)




def _sid_in_clause(
    sid_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str = "sid",
    prefix: str = "s",
) -> str:
    """返回形如 ' AND sa.sid IN (:s0,:s1)' 的片段并写入 params。

    sid_filter is None → 返回 ''(admin 不限制)。
    sid_filter == []   → 调用方应已短路;这里防御性返回永假条件 ' AND 1=0'(绝不裸查泄漏)。
    """
    if sid_filter is None:
        return ""
    if not sid_filter:
        return " AND 1=0"
    placeholders = ",".join([f":{prefix}{i}" for i in range(len(sid_filter))])
    for i, v in enumerate(sid_filter):
        params[f"{prefix}{i}"] = str(v)
    return f" AND {col} IN ({placeholders})"




def _last_day(d: date) -> int:
    return monthrange(d.year, d.month)[1]


def parse_mtd_range() -> Dict[str, Any]:
    """MTD(month-to-date)主窗口 + 上月同段 baseline。

    数据延迟 1 天 → 截止昨日。对齐 mwkj2 /gmv:
      cur_start  = 本月 1 日
      cur_end    = 昨日
      base_start = 上月 1 日
      base_end   = 上月同 day(超出上月末则钳到末)
    返回字符串 YYYY-MM-DD + year/month/day。
    """
    today = date.today()
    yest = today - timedelta(days=1)
    cur_start = yest.replace(day=1)
    cur_end = yest
    day = yest.day
    base_start = (cur_start - timedelta(days=1)).replace(day=1)
    base_end = base_start.replace(day=min(day, _last_day(base_start)))
    fmt = lambda d: d.strftime("%Y-%m-%d")
    return {
        "start": fmt(cur_start),
        "end": fmt(cur_end),
        "base_start": fmt(base_start),
        "base_end": fmt(base_end),
        "year": yest.year,
        "month": yest.month,
        "day": day,
    }









def _sale_usd_join(alias_sa: str = "sa", alias_er: str = "er") -> str:
    return (
        f"LEFT JOIN monthly_exchange_rate {alias_er} "
        f"ON {alias_er}.currency_code = COALESCE({alias_sa}.currency,'USD') "
        f"AND {alias_er}.year = YEAR({alias_sa}.order_time) "
        f"AND {alias_er}.month = MONTH({alias_sa}.order_time)"
    )


def _margin_cny_join(alias_m: str = "m", alias_er: str = "er") -> str:
    return (
        f"LEFT JOIN monthly_exchange_rate {alias_er} "
        f"ON {alias_er}.currency_code = COALESCE({alias_m}.Currency,'USD') "
        f"AND {alias_er}.year = YEAR({alias_m}.datetime) "
        f"AND {alias_er}.month = MONTH({alias_m}.datetime)"
    )



_REV_USD = f"SUM(sa.Revenue * COALESCE(er.rate_to_usd, {_DEFAULT_USD_RATE}))"

_REV_CNY = f"SUM(sa.Revenue * COALESCE(er.rate_to_cny, {_DEFAULT_CNY_RATE}))"

_PROFIT_CNY = f"SUM(m.Gross_profit * COALESCE(er.rate_to_cny, {_DEFAULT_CNY_RATE}))"

_AMOUNT_CNY = f"SUM(m.amount * COALESCE(er.rate_to_cny, {_DEFAULT_CNY_RATE}))"






def fetch_teams(conn, sid_filter: Optional[List[str]]) -> List[Dict[str, Any]]:
    """返回 [{team, shop_count, bucket}, ...],按 shop_count 倒序。

    展示维度(L1b):排除 Marketing_Team 为 NULL/''/'迈为'。store-scope 按 sid 收敛——
    可见集为空的 team 自然不出现。sid_filter == [] 由调用方短路。
    """
    params: Dict[str, Any] = {}
    sid_clause = _sid_in_clause(sid_filter, params, col="sid", prefix="t")
    sql = f"""
        SELECT TRIM(Marketing_Team) AS team, COUNT(*) AS shop_count
        FROM amz_shop_list
        WHERE Marketing_Team IS NOT NULL AND TRIM(Marketing_Team) <> ''
          AND TRIM(Marketing_Team) <> :exclude_team
          {sid_clause}
        GROUP BY TRIM(Marketing_Team)
        HAVING COUNT(*) > 0
        ORDER BY shop_count DESC
    """
    params["exclude_team"] = _EXCLUDE_TEAM
    rows = conn.execute(text(sql), params).mappings().all()
    return [
        {
            "team": r["team"],
            "shop_count": _to_int(r["shop_count"]),
            "bucket": team_bucket(r["team"]),
        }
        for r in rows
    ]






def _aggregate_revenue_usd(conn, start: str, end: str, sid_filter) -> Dict[str, float]:
    """sale_all:营收 USD/CNY + 销量(Sales)+ 订单数(Order_volume),窗口 [start,end]。"""
    p: Dict[str, Any] = {"start": start, "end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="r")
    row = conn.execute(text(f"""
        SELECT
            COALESCE({_REV_USD}, 0)               AS revenue_usd,
            COALESCE({_REV_CNY}, 0)               AS revenue_cny,
            COALESCE(SUM(sa.Sales), 0)            AS volume,
            COALESCE(SUM(sa.Order_volume), 0)     AS orders
        FROM sale_all sa
        {_sale_usd_join()}
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {sid_clause}
    """), p).mappings().first()
    return {
        "revenue_usd": _to_float(row["revenue_usd"]) if row else 0.0,
        "revenue_cny": _to_float(row["revenue_cny"]) if row else 0.0,
        "volume": _to_int(row["volume"]) if row else 0,
        "orders": _to_int(row["orders"]) if row else 0,
    }


def _aggregate_profit_cny(conn, start: str, end: str, sid_filter) -> float:
    """margin:利润 CNY,窗口 [start,end]。"""
    p: Dict[str, Any] = {"start": start, "end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="m.sid", prefix="p")
    row = conn.execute(text(f"""
        SELECT COALESCE({_PROFIT_CNY}, 0) AS profit_cny
        FROM margin m
        {_margin_cny_join()}
        WHERE m.datetime >= :start AND m.datetime <= :end
          {sid_clause}
    """), p).mappings().first()
    return _to_float(row["profit_cny"]) if row else 0.0


def _aggregate_avg_daily_volume(conn, end: str, sid_filter) -> float:
    """近 7 日(end 截止)sale_all 日均销量(Sales)。对齐 mwkj2 /avg-daily-sales-7days。"""
    end_d = datetime.strptime(end, "%Y-%m-%d").date()
    start7 = (end_d - timedelta(days=6)).strftime("%Y-%m-%d")
    p: Dict[str, Any] = {"start": start7, "end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="v")
    row = conn.execute(text(f"""
        SELECT COALESCE(SUM(sa.Sales), 0) AS total
        FROM sale_all sa
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {sid_clause}
    """), p).mappings().first()
    total = _to_int(row["total"]) if row else 0
    return round(total / 7.0, 1)


def _build_kpi(rev: Dict[str, float], profit_cny: float, avg_daily: float) -> Dict[str, Any]:
    return {
        "revenue_usd": round(rev["revenue_usd"], 2),
        "revenue_cny": round(rev["revenue_cny"], 2),
        "volume": rev["volume"],
        "orders": rev["orders"],
        "profit_cny": round(profit_cny, 2),
        "avg_daily_volume": avg_daily,
        
        
        
        "profit_rate": round(_safe(profit_cny, rev["revenue_cny"]) * 100, 2),
    }


def fetch_summary(conn, rng: Dict[str, Any], sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """MTD 主窗口 + 上月同段 baseline 各跑一次,带环比。

    返回 {range, current, baseline, growth}。growth 每项 prev<=0 → None。
    """
    cur_rev = _aggregate_revenue_usd(conn, rng["start"], rng["end"], sid_filter)
    cur_profit = _aggregate_profit_cny(conn, rng["start"], rng["end"], sid_filter)
    cur_avg = _aggregate_avg_daily_volume(conn, rng["end"], sid_filter)
    current = _build_kpi(cur_rev, cur_profit, cur_avg)

    base_rev = _aggregate_revenue_usd(conn, rng["base_start"], rng["base_end"], sid_filter)
    base_profit = _aggregate_profit_cny(conn, rng["base_start"], rng["base_end"], sid_filter)
    
    base_avg = _aggregate_avg_daily_volume(conn, rng["base_end"], sid_filter)
    baseline = _build_kpi(base_rev, base_profit, base_avg)

    growth = {
        "revenue_usd": _growth(current["revenue_usd"], baseline["revenue_usd"]),
        "revenue_cny": _growth(current["revenue_cny"], baseline["revenue_cny"]),
        "volume": _growth(current["volume"], baseline["volume"]),
        "profit_cny": _growth(current["profit_cny"], baseline["profit_cny"]),
        "avg_daily_volume": _growth(current["avg_daily_volume"], baseline["avg_daily_volume"]),
        "profit_rate": _growth(current["profit_rate"], baseline["profit_rate"]),
    }
    return {
        "range": {
            "start": rng["start"], "end": rng["end"],
            "base_start": rng["base_start"], "base_end": rng["base_end"],
        },
        "current": current,
        "baseline": baseline,
        "growth": growth,
    }


def empty_summary(rng: Dict[str, Any], scope_label: str) -> Dict[str, Any]:
    """无可见店铺零值结构(绝不裸查)。"""
    zero = {
        "revenue_usd": 0.0, "revenue_cny": 0.0, "volume": 0, "orders": 0,
        "profit_cny": 0.0, "avg_daily_volume": 0.0, "profit_rate": 0.0,
    }
    return {
        "range": {
            "start": rng["start"], "end": rng["end"],
            "base_start": rng["base_start"], "base_end": rng["base_end"],
        },
        "current": dict(zero),
        "baseline": dict(zero),
        "growth": {k: None for k in zero},
        "scope_label": scope_label,
    }






def fetch_share(
    conn,
    dimension: str,
    metric: str,
    rng: Dict[str, Any],
    sid_filter: Optional[List[str]],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    start, end = rng["start"], rng["end"]
    group_col = "s.Merchandising" if dimension == "merchandising" else "s.Marketing_Team"

    if metric == "profit":
        
        p: Dict[str, Any] = {"start": start, "end": end}
        sid_clause = _sid_in_clause(sid_filter, p, col="m.sid", prefix="sh")
        rows = conn.execute(text(f"""
            SELECT
                {group_col} AS name,
                s.Marketing_Team AS team,
                COALESCE({_PROFIT_CNY}, 0) AS value
            FROM margin m
            JOIN amz_shop_list s ON s.sid = m.sid
            {_margin_cny_join()}
            WHERE m.datetime >= :start AND m.datetime <= :end
              AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
              AND TRIM(s.Marketing_Team) <> :exclude_team
              {sid_clause}
            GROUP BY {group_col}, s.Marketing_Team
        """), {**p, "exclude_team": _EXCLUDE_TEAM}).mappings().all()
        currency = "CNY"
    else:
        
        value_expr = _REV_USD if metric == "revenue" else "SUM(sa.Sales)"
        currency = "USD" if metric == "revenue" else ""
        p = {"start": start, "end": end}
        sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="sh")
        rows = conn.execute(text(f"""
            SELECT
                {group_col} AS name,
                s.Marketing_Team AS team,
                COALESCE({value_expr}, 0) AS value
            FROM sale_all sa
            JOIN amz_shop_list s ON s.sid = sa.sid
            {_sale_usd_join()}
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
              AND TRIM(s.Marketing_Team) <> :exclude_team
              {sid_clause}
            GROUP BY {group_col}, s.Marketing_Team
        """), {**p, "exclude_team": _EXCLUDE_TEAM}).mappings().all()

    
    acc: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        name = (r["name"] or "未分配").strip() or "未分配"
        a = acc.setdefault(name, {"value": 0.0, "jp": 0, "ph": 0, "other": 0})
        a["value"] += _to_float(r["value"])
        a[team_bucket(r["team"])] += 1
    items = []
    for name, a in acc.items():
        
        bucket = max(("jp", "ph", "other"), key=lambda k: a[k])
        items.append({
            "name": name,
            "value": round(a["value"], 2),
            "bucket": bucket,
        })
    items.sort(key=lambda x: x["value"], reverse=True)
    return {"dimension": dimension, "metric": metric, "currency": currency, "items": items}






def _trend_daily30(conn, end: str, sid_filter) -> List[Dict[str, Any]]:
    """近 30 天每日销售额(USD)+ 去年同一日历日同比。对齐 mwkj2 daily-sales-trend。"""
    end_d = datetime.strptime(end, "%Y-%m-%d").date()
    start_d = end_d - timedelta(days=29)
    ly_start = start_d.replace(year=start_d.year - 1)
    ly_end = end_d.replace(year=end_d.year - 1)

    def _daily_map(s: date, e: date) -> Dict[str, float]:
        p: Dict[str, Any] = {"start": s.strftime("%Y-%m-%d"), "end": e.strftime("%Y-%m-%d")}
        sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="d")
        rows = conn.execute(text(f"""
            SELECT sa.order_time AS d, COALESCE({_REV_USD}, 0) AS v
            FROM sale_all sa
            {_sale_usd_join()}
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {sid_clause}
            GROUP BY sa.order_time
        """), p).mappings().all()
        return {str(r["d"]): _to_float(r["v"]) for r in rows}

    cur = _daily_map(start_d, end_d)
    ly = _daily_map(ly_start, ly_end)
    points = []
    for i in range(30):
        d = start_d + timedelta(days=i)
        ld = d.replace(year=d.year - 1)
        points.append({
            "label": d.strftime("%m-%d"),
            "date": d.strftime("%Y-%m-%d"),
            "sales": round(cur.get(d.strftime("%Y-%m-%d"), 0.0), 2),
            "compare": round(ly.get(ld.strftime("%Y-%m-%d"), 0.0), 2),
        })
    return points


def _trend_weekly4(conn, end: str, sid_filter) -> List[Dict[str, Any]]:
    """近 4 周(每 7 天一桶,end 截止)销售额 USD。"""
    end_d = datetime.strptime(end, "%Y-%m-%d").date()
    points = []
    for w in range(3, -1, -1):
        w_end = end_d - timedelta(days=7 * w)
        w_start = w_end - timedelta(days=6)
        p: Dict[str, Any] = {"start": w_start.strftime("%Y-%m-%d"), "end": w_end.strftime("%Y-%m-%d")}
        sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="w")
        row = conn.execute(text(f"""
            SELECT COALESCE({_REV_USD}, 0) AS v
            FROM sale_all sa
            {_sale_usd_join()}
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {sid_clause}
        """), p).mappings().first()
        points.append({
            "label": f"{w_start.strftime('%m/%d')}~{w_end.strftime('%m/%d')}",
            "sales": round(_to_float(row["v"]) if row else 0.0, 2),
            "compare": 0.0,
        })
    return points


def _trend_monthly4(conn, rng: Dict[str, Any], sid_filter) -> List[Dict[str, Any]]:
    """近 4 个月(含本月 MTD)销售额 USD。"""
    end_year, end_month = rng["year"], rng["month"]
    points = []
    for back in range(3, -1, -1):
        y, mth = end_year, end_month - back
        while mth <= 0:
            mth += 12
            y -= 1
        m_start = date(y, mth, 1)
        if y == end_year and mth == end_month:
            m_end = datetime.strptime(rng["end"], "%Y-%m-%d").date()  
        else:
            m_end = date(y, mth, monthrange(y, mth)[1])
        p: Dict[str, Any] = {"start": m_start.strftime("%Y-%m-%d"), "end": m_end.strftime("%Y-%m-%d")}
        sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="mo")
        row = conn.execute(text(f"""
            SELECT COALESCE({_REV_USD}, 0) AS v
            FROM sale_all sa
            {_sale_usd_join()}
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {sid_clause}
        """), p).mappings().first()
        points.append({
            "label": f"{y}-{mth:02d}",
            "sales": round(_to_float(row["v"]) if row else 0.0, 2),
            "compare": 0.0,
        })
    return points


def fetch_trend(conn, span: str, rng: Dict[str, Any], sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """span=daily30|weekly4|monthly4。daily30 含去年同比(compare)。金额 USD。"""
    if span == "weekly4":
        points = _trend_weekly4(conn, rng["end"], sid_filter)
    elif span == "monthly4":
        points = _trend_monthly4(conn, rng, sid_filter)
    else:
        span = "daily30"
        points = _trend_daily30(conn, rng["end"], sid_filter)
    return {"span": span, "currency": "USD", "points": points}






def _ranking_window_dates(window: str, base_date: Optional[str]) -> Tuple[str, str, str, str]:
    """返回 (start, end, base_start, base_end)。

    window='day'  → 昨日单日(end=昨日,数据延迟1天,不取 -2);baseline = 上周同一日。
    window='week' → 近 7 天(end=昨日);baseline = 再往前 7 天。
    base_date 可显式指定 end(YYYY-MM-DD),否则默认昨日。
    """
    today = date.today()
    yest = today - timedelta(days=1)
    end_d = yest
    if base_date:
        try:
            end_d = datetime.strptime(base_date, "%Y-%m-%d").date()
            if end_d > yest:
                end_d = yest
        except ValueError:
            end_d = yest
    if window == "week":
        start_d = end_d - timedelta(days=6)
        b_end = start_d - timedelta(days=1)
        b_start = b_end - timedelta(days=6)
    else:
        start_d = end_d
        b_end = end_d - timedelta(days=7)
        b_start = b_end
    fmt = lambda d: d.strftime("%Y-%m-%d")
    return fmt(start_d), fmt(end_d), fmt(b_start), fmt(b_end)


def _rank_fetch_rows(conn, start: str, end: str, sid_filter) -> Dict[str, Dict[str, Any]]:
    """按运营(Merchandising)聚合:销量(sale_all.Sales)/ 销售额(USD)/ 利润(CNY)/ 站点。

    返回 {merchandising: {sales_volume, sales_amount_usd, profit_cny, team, bucket, sids:set}}。
    L2:逐 sale_all / margin 明细聚合,不走预聚合接口。

    ⚠️ 口径分歧(同 fetch_share):运营/分组列统一 JOIN amz_shop_list(INNER)取,sid 未命中
    shop_list 的明细行会被丢弃;源用 sale_all/margin 自带列。Marketing_Team/Merchandising 更
    权威,但与源对「孤儿 sid」归类不同(交付已 flag)。
    """
    acc: Dict[str, Dict[str, Any]] = {}

    
    p1: Dict[str, Any] = {"start": start, "end": end}
    sid1 = _sid_in_clause(sid_filter, p1, col="sa.sid", prefix="rk")
    sa_rows = conn.execute(text(f"""
        SELECT
            s.Merchandising AS merch,
            s.Marketing_Team AS team,
            COALESCE(SUM(sa.Sales), 0) AS volume,
            COALESCE({_REV_USD}, 0)    AS amount_usd
        FROM sale_all sa
        JOIN amz_shop_list s ON s.sid = sa.sid
        {_sale_usd_join()}
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
          AND TRIM(s.Marketing_Team) <> :exclude_team
          {sid1}
        GROUP BY s.Merchandising, s.Marketing_Team
    """), {**p1, "exclude_team": _EXCLUDE_TEAM}).mappings().all()
    for r in sa_rows:
        merch = (r["merch"] or "未分配").strip() or "未分配"
        a = acc.setdefault(merch, _empty_rank_acc())
        a["sales_volume"] += _to_int(r["volume"])
        a["sales_amount_usd"] += _to_float(r["amount_usd"])
        _mark_bucket(a, r["team"])

    
    p2: Dict[str, Any] = {"start": start, "end": end}
    sid2 = _sid_in_clause(sid_filter, p2, col="m.sid", prefix="rm")
    m_rows = conn.execute(text(f"""
        SELECT
            s.Merchandising AS merch,
            s.Marketing_Team AS team,
            COALESCE({_PROFIT_CNY}, 0) AS profit_cny
        FROM margin m
        JOIN amz_shop_list s ON s.sid = m.sid
        {_margin_cny_join()}
        WHERE m.datetime >= :start AND m.datetime <= :end
          AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
          AND TRIM(s.Marketing_Team) <> :exclude_team
          {sid2}
        GROUP BY s.Merchandising, s.Marketing_Team
    """), {**p2, "exclude_team": _EXCLUDE_TEAM}).mappings().all()
    for r in m_rows:
        merch = (r["merch"] or "未分配").strip() or "未分配"
        a = acc.setdefault(merch, _empty_rank_acc())
        a["profit_cny"] += _to_float(r["profit_cny"])
        _mark_bucket(a, r["team"])

    return acc


def _empty_rank_acc() -> Dict[str, Any]:
    return {"sales_volume": 0, "sales_amount_usd": 0.0, "profit_cny": 0.0,
            "_jp": 0, "_ph": 0, "_other": 0}


def _mark_bucket(acc: Dict[str, Any], team: Optional[str]) -> None:
    b = team_bucket(team)
    acc["_" + b] = acc.get("_" + b, 0) + 1


def _resolve_bucket(acc: Dict[str, Any]) -> str:
    return max(("jp", "ph", "other"), key=lambda k: acc.get("_" + k, 0))


def fetch_rankings(
    conn,
    window: str,
    base_date: Optional[str],
    sid_filter: Optional[List[str]],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    start, end, b_start, b_end = _ranking_window_dates(window, base_date)
    cur = _rank_fetch_rows(conn, start, end, sid_filter)

    
    base = _rank_fetch_rows(conn, b_start, b_end, sid_filter)
    base_totals = {
        "sales_volume": sum(a["sales_volume"] for a in base.values()),
        "sales_amount_usd": round(sum(a["sales_amount_usd"] for a in base.values()), 2),
        "profit_cny": round(sum(a["profit_cny"] for a in base.values()), 2),
    }

    
    listing_cnt = _fetch_listing_count_by_merch(conn, end, sid_filter)
    
    avg_daily_vol = _fetch_avg_daily_volume_by_merch(conn, end, sid_filter)

    rows = []
    for merch, a in cur.items():
        bucket = _resolve_bucket(a)
        in_stock = listing_cnt.get(merch, 0)
        
        
        density = None
        if bucket == "ph" and in_stock > 0:
            density = round(avg_daily_vol.get(merch, 0.0) / in_stock, 2)
        rows.append({
            "merchandising": merch,
            "team": "",  
            "bucket": bucket,
            "sales_volume": a["sales_volume"],
            "sales_amount_usd": round(a["sales_amount_usd"], 2),
            "profit_cny": round(a["profit_cny"], 2),
            "in_stock_listings": in_stock,
            "density": density,
            "is_loss": a["profit_cny"] < 0,
        })

    
    def _rank(key, reverse=True):
        return sorted([dict(r) for r in rows], key=lambda x: (x[key] is None, x[key] or 0), reverse=reverse)

    rankings = {
        "sales_volume": _rank("sales_volume"),
        "sales_amount": _rank("sales_amount_usd"),
        "profit": _rank("profit_cny"),
        
        "density": [r for r in _rank("density") if r["density"] is not None],
    }
    totals = {
        "sales_volume": sum(r["sales_volume"] for r in rows),
        "sales_amount_usd": round(sum(r["sales_amount_usd"] for r in rows), 2),
        "profit_cny": round(sum(r["profit_cny"] for r in rows), 2),
    }
    return {
        "window": window,
        "date": end,
        "range": {"start": start, "end": end, "base_start": b_start, "base_end": b_end},
        "totals": totals,
        "base_totals": base_totals,
        "rankings": rankings,
    }


def _fetch_listing_count_by_merch(conn, end: str, sid_filter) -> Dict[str, int]:
    """每运营在售 listing 数(afn_fulfillable_quantity>0,status=1,is_delete=0)。密度分母。

    L2:逐 listing 明细计数;store-scope 按 l.sid。
    """
    p: Dict[str, Any] = {"mature_end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="li.sid", prefix="lc")
    rows = conn.execute(text(f"""
        SELECT s.Merchandising AS merch, COUNT(*) AS cnt
        FROM (
            SELECT sid, ASIN, MIN(DATE(listing_date)) AS listing_date
            FROM listing
            WHERE status = '1' AND is_delete = '0'
              AND CAST(COALESCE(NULLIF(afn_fulfillable_quantity,''),'0') AS UNSIGNED) > 0
            GROUP BY sid, ASIN
        ) li
        JOIN amz_shop_list s ON s.sid = li.sid
        LEFT JOIN (
            SELECT asin, MIN(DATE(shelf_time)) AS shelf_date
            FROM new_arrival_monitoring_history
            WHERE shelf_time IS NOT NULL AND asin IS NOT NULL AND asin <> ''
            GROUP BY asin
        ) na ON li.ASIN = na.asin COLLATE utf8mb4_0900_ai_ci
        LEFT JOIN (
            SELECT asin, MIN(DATE(shelf_date)) AS shelf_date
            FROM puhuo_listing_grade_snapshot
            WHERE shelf_date IS NOT NULL AND asin IS NOT NULL AND asin <> ''
            GROUP BY asin
        ) pg ON li.ASIN = pg.asin COLLATE utf8mb4_0900_ai_ci
        WHERE COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date)) IS NOT NULL
          AND DATEDIFF(:mature_end, COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date))) >= 14
          AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'
          AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
          AND TRIM(s.Marketing_Team) <> :exclude_team
          {sid_clause}
        GROUP BY s.Merchandising
    """), {**p, "exclude_team": _EXCLUDE_TEAM}).mappings().all()
    out: Dict[str, int] = {}
    for r in rows:
        merch = (r["merch"] or "未分配").strip() or "未分配"
        out[merch] = out.get(merch, 0) + _to_int(r["cnt"])
    return out


def _fetch_avg_daily_volume_by_merch(conn, end: str, sid_filter) -> Dict[str, float]:
    """See the collaboration README for environment and data scope."""
    end_d = datetime.strptime(end, "%Y-%m-%d").date()
    start7 = (end_d - timedelta(days=6)).strftime("%Y-%m-%d")
    p: Dict[str, Any] = {"start": start7, "end": end, "mature_end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="d7")
    rows = conn.execute(text(f"""
        SELECT s.Merchandising AS merch, COALESCE(SUM(sa.Sales), 0) AS s7
        FROM sale_all sa
        JOIN amz_shop_list s ON s.sid = sa.sid
        JOIN (
            SELECT sid, ASIN, MIN(DATE(listing_date)) AS listing_date
            FROM listing
            WHERE status = '1' AND is_delete = '0'
              AND CAST(COALESCE(NULLIF(afn_fulfillable_quantity,''),'0') AS UNSIGNED) > 0
            GROUP BY sid, ASIN
        ) li ON li.sid = sa.sid AND sa.ASIN = li.ASIN COLLATE utf8mb4_0900_ai_ci
        LEFT JOIN (
            SELECT asin, MIN(DATE(shelf_time)) AS shelf_date
            FROM new_arrival_monitoring_history
            WHERE shelf_time IS NOT NULL AND asin IS NOT NULL AND asin <> ''
            GROUP BY asin
        ) na ON sa.ASIN = na.asin COLLATE utf8mb4_0900_ai_ci
        LEFT JOIN (
            SELECT asin, MIN(DATE(shelf_date)) AS shelf_date
            FROM puhuo_listing_grade_snapshot
            WHERE shelf_date IS NOT NULL AND asin IS NOT NULL AND asin <> ''
            GROUP BY asin
        ) pg ON sa.ASIN = pg.asin COLLATE utf8mb4_0900_ai_ci
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          AND COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date)) IS NOT NULL
          AND DATEDIFF(:mature_end, COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date))) >= 14
          AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'
          AND s.Marketing_Team IS NOT NULL AND TRIM(s.Marketing_Team) <> ''
          AND TRIM(s.Marketing_Team) <> :exclude_team
          {sid_clause}
        GROUP BY s.Merchandising
    """), {**p, "exclude_team": _EXCLUDE_TEAM}).mappings().all()
    out: Dict[str, float] = {}
    for r in rows:
        merch = (r["merch"] or "未分配").strip() or "未分配"
        out[merch] = out.get(merch, 0.0) + _to_float(r["s7"]) / 7.0
    return out






def fetch_distribution(conn, rng: Dict[str, Any], sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """国家(销售额USD / 利润CNY / 店铺人员数)+ 品类 TOP10(USD)+ 目标达成(JP 三组)。"""
    start, end = rng["start"], rng["end"]

    country = _fetch_country_distribution(conn, start, end, sid_filter)
    category = _fetch_category_distribution(conn, start, end, sid_filter)
    targets = _fetch_sales_targets(conn, rng, sid_filter)
    return {"country": country, "category": category, "targets": targets}


def _fetch_country_distribution(conn, start, end, sid_filter) -> Dict[str, List[Dict[str, Any]]]:
    """国家码 = shop_name 末段(SUBSTRING_INDEX(shop_name,'-',-1)),仅保留 2 位码(_country_list
    过滤,对齐 mwkj2 code.length===2)。

    sales(USD,sale_all)/ profit(CNY,margin)/ staff(amz_shop_list 店铺数 by 国家)。
    """
    
    p1: Dict[str, Any] = {"start": start, "end": end}
    sid1 = _sid_in_clause(sid_filter, p1, col="sa.sid", prefix="co")
    sales_rows = conn.execute(text(f"""
        SELECT SUBSTRING_INDEX(sa.shop_name, '-', -1) AS country,
               COALESCE({_REV_USD}, 0) AS v
        FROM sale_all sa
        {_sale_usd_join()}
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          AND sa.shop_name IS NOT NULL AND sa.shop_name <> ''
          {sid1}
        GROUP BY SUBSTRING_INDEX(sa.shop_name, '-', -1)
    """), p1).mappings().all()
    sales = _country_list(sales_rows)

    
    p2: Dict[str, Any] = {"start": start, "end": end}
    sid2 = _sid_in_clause(sid_filter, p2, col="m.sid", prefix="cp")
    profit_rows = conn.execute(text(f"""
        SELECT SUBSTRING_INDEX(m.shop, '-', -1) AS country,
               COALESCE({_PROFIT_CNY}, 0) AS v
        FROM margin m
        {_margin_cny_join()}
        WHERE m.datetime >= :start AND m.datetime <= :end
          AND m.shop IS NOT NULL AND m.shop <> ''
          {sid2}
        GROUP BY SUBSTRING_INDEX(m.shop, '-', -1)
    """), p2).mappings().all()
    profit = _country_list(profit_rows)

    
    p3: Dict[str, Any] = {}
    sid3 = _sid_in_clause(sid_filter, p3, col="sid", prefix="cs")
    staff_rows = conn.execute(text(f"""
        SELECT SUBSTRING_INDEX(Shop_Name, '-', -1) AS country, COUNT(*) AS v
        FROM amz_shop_list
        WHERE Shop_Name IS NOT NULL AND Shop_Name <> ''
          AND Store_status LIKE '%正常%'
          {sid3}
        GROUP BY SUBSTRING_INDEX(Shop_Name, '-', -1)
    """), p3).mappings().all()
    staff = _country_list(staff_rows)
    return {"sales": sales, "profit": profit, "staff": staff}


def _country_list(rows) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    out = []
    for r in rows:
        name = (r["country"] or "").strip()
        if len(name) != 2:
            continue
        out.append({"name": name, "value": round(_to_float(r["v"]), 2)})
    out.sort(key=lambda x: x["value"], reverse=True)
    return out


def _fetch_category_distribution(conn, start, end, sid_filter) -> List[Dict[str, Any]]:
    """品类 TOP10(销售额 USD)。seller_category 经 category_mapping 归一。

    复用 amz_inventory 的解析链(_normalize_category)做归一,'未分类' 仍计入但通常排末位。
    """
    mapping = _fetch_category_mapping(conn)
    p: Dict[str, Any] = {"start": start, "end": end}
    sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="ca")
    rows = conn.execute(text(f"""
        SELECT sa.seller_category AS cat,
               sa.product_name    AS pname,
               COALESCE({_REV_USD}, 0) AS v
        FROM sale_all sa
        {_sale_usd_join()}
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {sid_clause}
        GROUP BY sa.seller_category, sa.product_name
    """), p).mappings().all()
    acc: Dict[str, float] = {}
    for r in rows:
        cat = _normalize_category((r["cat"] or "").strip(), r["pname"] or "", mapping)
        acc[cat] = acc.get(cat, 0.0) + _to_float(r["v"])
    items = [{"name": k, "value": round(v, 2)} for k, v in acc.items()]
    items.sort(key=lambda x: x["value"], reverse=True)
    return items[:10]


def _fetch_sales_targets(conn, rng: Dict[str, Any], sid_filter) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    
    trows = conn.execute(text("""
        SELECT team, sales_target FROM target
        WHERE year = :y AND month = :m
    """), {"y": rng["year"], "m": rng["month"]}).mappings().all()
    target_map = {r["team"]: _to_float(r["sales_target"]) * 10000 for r in trows}

    
    p: Dict[str, Any] = {"start": rng["start"], "end": rng["end"]}
    sid_clause = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="tg")
    arows = conn.execute(text(f"""
        SELECT s.Marketing_Team AS team, COALESCE({_REV_USD}, 0) AS v
        FROM sale_all sa
        JOIN amz_shop_list s ON s.sid = sa.sid
        {_sale_usd_join()}
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {sid_clause}
        GROUP BY s.Marketing_Team
    """), p).mappings().all()
    actual_map = {r["team"]: _to_float(r["v"]) for r in arows}

    
    out = []
    for team in JP_GROUPS:
        tgt = target_map.get(team, 0.0)
        actual = actual_map.get(team, 0.0)
        out.append({
            "team": team,
            "bucket": team_bucket(team),
            "target_usd": round(tgt, 2),
            "actual_usd": round(actual, 2),
            "achieve_rate": round(_safe(actual, tgt) * 100, 1),
        })
    out.sort(key=lambda x: x["target_usd"], reverse=True)
    return out




def _fetch_category_mapping(conn) -> Dict[str, str]:
    """category_mapping: original_category → unified_chinese(复用 amz_inventory)。"""
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}



_KEYWORD_RULES = [
    (["狗", "猫", "宠物", "牵引", "pet", "dog", "cat"], "宠物用品"),
    (["派对", "装扮", "套装", "配饰", "气球", "玩具", "摆件"], "玩具和游戏"),
    (["抱枕", "窗帘", "收纳", "挂钩", "理线器"], "家居与厨房"),
    (["化妆包", "卸妆", "美甲", "粉扑"], "美妆"),
    (["腰包", "手拿包", "发夹", "发饰", "丝巾"], "时尚"),
]


def _match_keyword_cat(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    for keywords, cat in _KEYWORD_RULES:
        for kw in keywords:
            if kw in name:
                return cat
    return None


def _normalize_category(
    raw: Optional[str],
    product_name: Optional[str],
    mapping_dict: Dict[str, str],
) -> str:
    """seller_category 原始值 → 统一中文类目(复用 amz_inventory 解析链)。

    去 [ ] " → 取 JSON 首元素 → ' in ' / ' en ' 取末段 → category_mapping 映射
    → 仍'未分类'时按商品名关键词兜底。返回 '未分类' 表示无法归类。
    """
    cat = (raw or "").strip()
    if cat.startswith("["):
        inner = cat.strip("[]")
        first = inner.split(",")[0].strip().strip('"').strip("'")
        cat = first
    else:
        cat = cat.replace("[", "").replace("]", "").replace('"', "")
    if " in " in cat:
        cat = cat.split(" in ")[-1].strip()
    if " en " in cat:
        cat = cat.split(" en ")[-1].strip()
    if cat in mapping_dict:
        cat = mapping_dict[cat]
    if not cat or cat == "未分类":
        kw = _match_keyword_cat(product_name)
        if kw:
            return kw
        return "未分类"
    return cat
