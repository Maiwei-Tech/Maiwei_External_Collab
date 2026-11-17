"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

from sqlalchemy import text






JP_GROUPS: Tuple[str, ...] = ("演示人员005", "演示人员046", "演示人员015")
PH_GROUPS: Tuple[str, ...] = ("演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH")
_JP_SET = set(JP_GROUPS)
_PH_SET = set(PH_GROUPS)


def team_bucket(marketing_team: Optional[str]) -> str:
    """See the collaboration README for environment and data scope."""
    team = (marketing_team or "").strip()
    if team in _JP_SET:
        return "jp"
    if team in _PH_SET:
        return "ph"
    return "other"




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




def translate_portal_names_to_shop_names(conn, portal_names: List[str]) -> List[str]:
    """把门户 Store.name 翻译成业务库 amz_shop_list.Shop_Name 列表。

    广告侧 sp_report_daily.shop_name / margin.shop 用的是 **Shop_Name(店铺全名)**,
    不是 sid——这是与库存 pilot(restock_board.translate_portal_names_to_sids 取 sid)
    的唯一区别(迁移铁律 L5)。

    门户 Store.name 与 amz_shop_list.Shop_Name 同一字符串域(pilot 已用
    `WHERE Shop_Name IN (Store.name)` 验证),故此处只是把 pilot 的 `SELECT sid`
    改成 `SELECT Shop_Name`,scope 链即闭合。
    """
    if not portal_names:
        return []
    placeholders = ",".join([f":n{i}" for i in range(len(portal_names))])
    params = {f"n{i}": v for i, v in enumerate(portal_names)}
    sql = f"SELECT DISTINCT Shop_Name FROM amz_shop_list WHERE Shop_Name IN ({placeholders})"
    rows = conn.execute(text(sql), params).fetchall()
    return [str(r[0]) for r in rows if r[0] is not None]




def _shop_in_clause(
    shop_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str,
    prefix: str,
) -> str:
    """返回形如 ' AND d.shop_name IN (:p0,:p1)' 的片段并写入 params。

    shop_filter is None → 返回 ''(admin 不限制)。
    shop_filter == []   → 调用方应已短路;这里防御性返回永假条件 ' AND 1=0'。
    其余 → ' AND {col} IN (...)'。
    """
    if shop_filter is None:
        return ""
    if not shop_filter:
        return " AND 1=0"
    placeholders = ",".join([f":{prefix}{i}" for i in range(len(shop_filter))])
    for i, v in enumerate(shop_filter):
        params[f"{prefix}{i}"] = v
    return f" AND {col} IN ({placeholders})"




def _team_filter_clause(
    group: str,
    team: Optional[str],
    params: Dict[str, Any],
    prefix: str,
) -> str:
    """See the collaboration README for environment and data scope."""
    if team and isinstance(team, str) and team.strip() and team.strip() != "all":
        params[f"{prefix}_team"] = team.strip()
        return f" AND s.Marketing_Team = :{prefix}_team"
    if group == "jp":
        ph = ",".join([f":{prefix}_jp{i}" for i in range(len(JP_GROUPS))])
        for i, v in enumerate(JP_GROUPS):
            params[f"{prefix}_jp{i}"] = v
        return f" AND s.Marketing_Team IN ({ph})"
    if group == "ph":
        ph = ",".join([f":{prefix}_ph{i}" for i in range(len(PH_GROUPS))])
        for i, v in enumerate(PH_GROUPS):
            params[f"{prefix}_ph{i}"] = v
        return f" AND s.Marketing_Team IN ({ph})"
    return ""




_DATE_RE_LEN = 10  


def _parse_one(s: Optional[str]) -> Optional[date]:
    if not s or len(s) != _DATE_RE_LEN:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_ads_date_range(start: Optional[str], end: Optional[str]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    today = date.today()
    yest = today - timedelta(days=1)
    s = _parse_one(start)
    e = _parse_one(end)
    if s is None and e is None:
        s = e = yest
    elif s is not None and e is None:
        e = s
    elif s is None and e is not None:
        s = e
    if s > e:
        s, e = e, s
    
    if e > yest:
        e = yest
    if s > e:
        s = e
    days = (e - s).days + 1
    base_end = s - timedelta(days=1)
    base_start = base_end - timedelta(days=days - 1)
    fmt = lambda d: d.strftime("%Y-%m-%d")
    return {
        "start": fmt(s),
        "end": fmt(e),
        "days": days,
        "base_start": fmt(base_start),
        "base_end": fmt(base_end),
    }






def fetch_teams(conn, shop_filter: Optional[List[str]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    params: Dict[str, Any] = {}
    shop_clause = _shop_in_clause(shop_filter, params, col="Shop_Name", prefix="t")
    sql = f"""
        SELECT Marketing_Team AS team, COUNT(*) AS shop_count
        FROM amz_shop_list
        WHERE Marketing_Team IS NOT NULL AND Marketing_Team <> ''
          AND Marketing_Team <> '迈为'
          {shop_clause}
        GROUP BY Marketing_Team
        HAVING COUNT(*) > 0
        ORDER BY shop_count DESC
    """
    rows = conn.execute(text(sql), params).mappings().all()
    return [
        {
            "team": r["team"],
            "shop_count": _to_int(r["shop_count"]),
            "bucket": team_bucket(r["team"]),
        }
        for r in rows
    ]






def _aggregate_range_usd(
    conn,
    start: str,
    end: str,
    group: str,
    team: Optional[str],
    shop_filter: Optional[List[str]],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    p_ads: Dict[str, Any] = {"start": start, "end": end}
    ads_team = _team_filter_clause(group, team, p_ads, prefix="a")
    ads_shop = _shop_in_clause(shop_filter, p_ads, col="d.shop_name", prefix="as")
    ads_row = conn.execute(text(f"""
        SELECT
            COALESCE(SUM(d.cost  * COALESCE(er.rate_to_usd, 1)), 0) AS cost_usd,
            COALESCE(SUM(d.sales * COALESCE(er.rate_to_usd, 1)), 0) AS sales_usd,
            COALESCE(SUM(d.orders), 0)      AS orders,
            COALESCE(SUM(d.impressions), 0) AS impressions,
            COALESCE(SUM(d.clicks), 0)      AS clicks,
            COUNT(DISTINCT d.shop_name)     AS ads_shop_count
        FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
        JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(s.Currency, 'USD')
           AND er.year  = YEAR(d.report_date)
           AND er.month = MONTH(d.report_date)
        WHERE d.report_date >= :start AND d.report_date <= :end
          AND d.entity_level = '商品广告'
          {ads_team}
          {ads_shop}
    """), p_ads).mappings().first()

    
    p_mar: Dict[str, Any] = {"start": start, "end": end}
    mar_team = _team_filter_clause(group, team, p_mar, prefix="m")
    mar_shop = _shop_in_clause(shop_filter, p_mar, col="m.shop", prefix="ms")
    mar_row = conn.execute(text(f"""
        SELECT
            COALESCE(SUM(m.amount       * COALESCE(er.rate_to_usd, 1)), 0) AS revenue_usd,
            COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd,
            COUNT(DISTINCT m.shop)                                          AS margin_shop_count
        FROM margin m
        JOIN amz_shop_list s ON s.Shop_Name = m.shop
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(m.Currency, s.Currency, 'USD')
           AND er.year  = YEAR(m.datetime)
           AND er.month = MONTH(m.datetime)
        WHERE m.datetime >= :start AND m.datetime <= :end
          {mar_team}
          {mar_shop}
    """), p_mar).mappings().first()

    cost = _to_float(ads_row["cost_usd"]) if ads_row else 0.0
    sales = _to_float(ads_row["sales_usd"]) if ads_row else 0.0
    orders = _to_int(ads_row["orders"]) if ads_row else 0
    impressions = _to_int(ads_row["impressions"]) if ads_row else 0
    clicks = _to_int(ads_row["clicks"]) if ads_row else 0
    revenue = _to_float(mar_row["revenue_usd"]) if mar_row else 0.0
    profit = _to_float(mar_row["profit_usd"]) if mar_row else 0.0

    return {
        "cost": cost,
        "sales": sales,
        "orders": orders,
        "impressions": impressions,
        "clicks": clicks,
        "revenue": revenue,
        "profit": profit,
        "acos": _safe(cost, sales) * 100,
        "ctr": _safe(clicks, impressions) * 100,
        "cvr": _safe(orders, clicks) * 100,
        "cpc": _safe(cost, clicks),
        "ads_shop_count": _to_int(ads_row["ads_shop_count"]) if ads_row else 0,
        "margin_shop_count": _to_int(mar_row["margin_shop_count"]) if mar_row else 0,
    }


def fetch_summary(
    conn,
    group: str,
    team: Optional[str],
    rng: Dict[str, Any],
    shop_filter: Optional[List[str]],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    y = _aggregate_range_usd(conn, rng["start"], rng["end"], group, team, shop_filter)
    b = _aggregate_range_usd(conn, rng["base_start"], rng["base_end"], group, team, shop_filter)
    return {
        "date": rng["end"],
        "range": {
            "start": rng["start"],
            "end": rng["end"],
            "days": rng["days"],
            "base_start": rng["base_start"],
            "base_end": rng["base_end"],
        },
        "group": group,
        "yesterday": y,
        "baseline_7d": b,
    }


def empty_summary(group: str, rng: Dict[str, Any], scope_label: str) -> Dict[str, Any]:
    """无可见店铺时的零值结构(绝不发裸查)。"""
    zero = {
        "cost": 0.0, "sales": 0.0, "orders": 0, "impressions": 0, "clicks": 0,
        "revenue": 0.0, "profit": 0.0, "acos": 0.0, "ctr": 0.0, "cvr": 0.0,
        "cpc": 0.0, "ads_shop_count": 0, "margin_shop_count": 0,
    }
    return {
        "date": rng["end"],
        "range": {
            "start": rng["start"], "end": rng["end"], "days": rng["days"],
            "base_start": rng["base_start"], "base_end": rng["base_end"],
        },
        "group": group,
        "yesterday": dict(zero),
        "baseline_7d": dict(zero),
        "scope_label": scope_label,
    }






def fetch_shops(
    conn,
    group: str,
    team: Optional[str],
    rng: Dict[str, Any],
    shop_filter: Optional[List[str]],
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    start, end = rng["start"], rng["end"]

    
    p1: Dict[str, Any] = {"start": start, "end": end}
    tf1 = _team_filter_clause(group, team, p1, prefix="s1")
    shop1 = _shop_in_clause(shop_filter, p1, col="d.shop_name", prefix="sf1")
    ad_rows = conn.execute(text(f"""
        SELECT
            d.shop_name AS shop_name,
            s.Marketing_Team AS team,
            s.Merchandising AS merchandising,
            s.Currency AS currency,
            COALESCE(SUM(d.cost),0)        AS cost,
            COALESCE(SUM(d.sales),0)       AS sales,
            COALESCE(SUM(d.orders),0)      AS orders,
            COALESCE(SUM(d.impressions),0) AS impressions,
            COALESCE(SUM(d.clicks),0)      AS clicks
        FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
        JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
        WHERE d.report_date >= :start AND d.report_date <= :end
          AND d.entity_level = '商品广告'
          {tf1}
          {shop1}
        GROUP BY d.shop_name, s.Marketing_Team, s.Merchandising, s.Currency
    """), p1).mappings().all()
    if not ad_rows:
        return []

    
    spark_end_d = datetime.strptime(end, "%Y-%m-%d").date()
    spark_start = (spark_end_d - timedelta(days=6)).strftime("%Y-%m-%d")
    p2: Dict[str, Any] = {"start": spark_start, "end": end}
    tf2 = _team_filter_clause(group, team, p2, prefix="s2")
    shop2 = _shop_in_clause(shop_filter, p2, col="d.shop_name", prefix="sf2")
    trend_rows = conn.execute(text(f"""
        SELECT d.shop_name AS shop_name, d.report_date AS report_date, SUM(d.cost) AS cost
        FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
        JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
        WHERE d.report_date >= :start AND d.report_date <= :end
          AND d.entity_level = '商品广告'
          {tf2}
          {shop2}
        GROUP BY d.shop_name, d.report_date
        ORDER BY d.shop_name, d.report_date
    """), p2).mappings().all()
    trend_map: Dict[str, List[float]] = {}
    for r in trend_rows:
        trend_map.setdefault(r["shop_name"], []).append(_to_float(r["cost"]))

    
    p3: Dict[str, Any] = {"start": start, "end": end}
    tf3 = _team_filter_clause(group, team, p3, prefix="s3")
    shop3 = _shop_in_clause(shop_filter, p3, col="m.shop", prefix="sf3")
    profit_rows = conn.execute(text(f"""
        SELECT m.shop AS shop_name,
               SUM(m.Gross_profit) AS profit,
               SUM(m.amount)       AS revenue,
               SUM(m.volume)       AS units
        FROM margin m
        JOIN amz_shop_list s ON s.Shop_Name = m.shop
        WHERE m.datetime >= :start AND m.datetime <= :end
          {tf3}
          {shop3}
        GROUP BY m.shop
    """), p3).mappings().all()
    profit_map: Dict[str, Dict[str, float]] = {}
    for r in profit_rows:
        profit_map[r["shop_name"]] = {
            "profit": _to_float(r["profit"]),
            "revenue": _to_float(r["revenue"]),
            "units": _to_float(r["units"]),
        }

    
    missing = [r["shop_name"] for r in ad_rows if not r["currency"]]
    currency_map: Dict[str, str] = {}
    if missing:
        pc: Dict[str, Any] = {}
        ph = ",".join([f":c{i}" for i in range(len(missing))])
        for i, v in enumerate(missing):
            pc[f"c{i}"] = v
        cur_rows = conn.execute(text(f"""
            SELECT shop, Currency FROM margin
            WHERE shop IN ({ph})
            GROUP BY shop, Currency
        """), pc).mappings().all()
        for c in cur_rows:
            if c["shop"] not in currency_map and c["Currency"]:
                currency_map[c["shop"]] = c["Currency"]

    
    out: List[Dict[str, Any]] = []
    for r in ad_rows:
        cost = _to_float(r["cost"])
        sales = _to_float(r["sales"])
        clicks = _to_int(r["clicks"])
        impressions = _to_int(r["impressions"])
        orders = _to_int(r["orders"])
        p = profit_map.get(r["shop_name"], {"profit": 0.0, "revenue": 0.0, "units": 0.0})
        out.append({
            "shop_name": r["shop_name"],
            "team": r["team"] or "",
            "merchandising": r["merchandising"] or "",
            "currency": r["currency"] or currency_map.get(r["shop_name"], ""),
            "bucket": team_bucket(r["team"]),
            "cost": cost,
            "sales": sales,
            "orders": orders,
            "impressions": impressions,
            "clicks": clicks,
            "acos": _safe(cost, sales) * 100,
            "ctr": _safe(clicks, impressions) * 100,
            "cvr": _safe(orders, clicks) * 100,
            "cpc": _safe(cost, clicks),
            "profit": p["profit"],
            "revenue": p["revenue"],
            "units": _to_int(p["units"]),
            "acoas": _safe(cost, p["revenue"]) * 100,
            "cost_trend_7d": trend_map.get(r["shop_name"], []),
        })
    
    out.sort(key=lambda x: x["cost"], reverse=True)
    return out
