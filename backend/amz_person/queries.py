"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

from sqlalchemy import text


from restock_board.queries import translate_portal_names_to_sids  # noqa: F401  (re-export 供 router import)





JP_GROUPS: Tuple[str, ...] = ("演示人员005", "演示人员046", "演示人员015")
PH_GROUPS: Tuple[str, ...] = ("演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH")
_JP_SET = set(JP_GROUPS)
_PH_SET = set(PH_GROUPS)


GROUP_LEADERS: Tuple[str, ...] = ("演示人员001", "演示人员013", "演示人员004", "演示人员018", "演示人员017")


_EU_SUFFIXES = ("DE", "FR", "IT", "ES", "SE", "PL", "NL", "BE", "TR", "IE")


def team_bucket(marketing_team: Optional[str]) -> str:
    """按 amz_shop_list.Marketing_Team 返回 'jp' / 'ph' / 'other'。

    'other' = 既不在 JP 也不在 PH 集合(如 '迈为' / NULL / 未知)。
    组感知图表上色 + KPI 卡库存口径切换均复用此判定(L1c)。
    """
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
    """a/x if x>0 else 0(对齐 mwkj2 growth/safe 语义)。"""
    af, xf = _to_float(a), _to_float(x)
    return af / xf if xf > 0 else 0.0


def _growth_pct(curr: float, prev: float) -> float:
    """环比涨跌幅(%)。prev<=0 → 0(对齐 mwkj2 growth=(a,b)=>(!b?0:((a-b)/b*100)))。"""
    if not prev or prev <= 0:
        return 0.0
    return round((curr - prev) / prev * 100, 1)




def _sid_in_clause(
    sid_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str = "sid",
    prefix: str = "s",
) -> str:
    """返回形如 ' AND sale_all.sid IN (:s0,:s1)' 的片段并写入 params。

    sid_filter is None → 返回 ''(admin 不限制)。
    sid_filter == []   → 调用方应已短路;这里防御性返回永假条件 ' AND 1=0'。
    """
    if sid_filter is None:
        return ""
    if not sid_filter:
        return " AND 1=0"
    placeholders = ",".join([f":{prefix}{i}" for i in range(len(sid_filter))])
    for i, v in enumerate(sid_filter):
        params[f"{prefix}{i}"] = str(v)
    return f" AND {col} IN ({placeholders})"






def _month_last_day(year: int, month: int) -> int:
    """返回某年某月的最后一天(28~31)。"""
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return (nxt - timedelta(days=1)).day


def parse_month_to_date_range() -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    now = date.today() - timedelta(days=1)
    year, month, day = now.year, now.month, now.day
    prev_year, prev_month = year, month - 1
    if prev_month == 0:
        prev_month, prev_year = 12, year - 1
    prev_day = min(day, _month_last_day(prev_year, prev_month))

    def s(y, m, d):  # noqa: E306
        return f"{y}-{m:02d}-{d:02d} 00:00:00"

    def e(y, m, d):  # noqa: E306
        return f"{y}-{m:02d}-{d:02d} 23:59:59"

    return {
        "year": year, "month": month,
        "prev_year": prev_year, "prev_month": prev_month,
        "curr_start": s(year, month, 1), "curr_end": e(year, month, day),
        "prev_start": s(prev_year, prev_month, 1), "prev_end": e(prev_year, prev_month, prev_day),
    }


def parse_explicit_range(start: Optional[str], end: Optional[str]) -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    if start and end and len(start) >= 10 and len(end) >= 10:
        return {"start": f"{start[:10]} 00:00:00", "end": f"{end[:10]} 23:59:59"}
    now = date.today() - timedelta(days=1)
    last = _month_last_day(now.year, now.month)
    return {
        "start": f"{now.year}-{now.month:02d}-01 00:00:00",
        "end": f"{now.year}-{now.month:02d}-{last:02d} 23:59:59",
    }




def fetch_exchange_rates(conn, years: List[int]) -> Dict[int, Dict[int, Dict[str, Dict[str, float]]]]:
    """SELECT monthly_exchange_rate WHERE year IN(...) → {year:{month:{cur:{usd,cny}}}}。

    与 mwkj2 fetchExchangeRates(utils.js L66)同结构。Python 端折算时查此 map。
    """
    years = sorted({int(y) for y in years if y})
    if not years:
        return {}
    ph = ",".join([f":y{i}" for i in range(len(years))])
    params = {f"y{i}": v for i, v in enumerate(years)}
    rows = conn.execute(text(f"""
        SELECT year, month, currency_code, rate_to_usd, rate_to_cny
        FROM monthly_exchange_rate WHERE year IN ({ph})
    """), params).mappings().all()
    out: Dict[int, Dict[int, Dict[str, Dict[str, float]]]] = {}
    for r in rows:
        y, m, cur = int(r["year"]), int(r["month"]), r["currency_code"]
        out.setdefault(y, {}).setdefault(m, {})[cur] = {
            "usd": _to_float(r["rate_to_usd"]),
            "cny": _to_float(r["rate_to_cny"]),
        }
    return out


def convert_currency(
    amount: float,
    currency: Optional[str],
    target: str,
    rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]],
    year: int,
    month: int,
) -> float:
    """对齐 mwkj2 utils.js convertCurrency(L116)。**缺失汇率 → 0(丢弃),非 1.0。**

    USD:USD 原值;有汇率 amount*usd;否则 0。
    CNY:RMB/CNY 原值;USD amount*(USD.cny 兜底 DEFAULT_CNY_RATE);有汇率 amount*cny;否则 0。
    """
    amt = _to_float(amount)
    if not amt:
        return 0.0
    cur = (currency or "").strip()
    month_rates = (rate_map.get(int(year), {}) or {}).get(int(month), {}) or {}
    if target == "USD":
        if cur == "USD":
            return amt
        if cur in month_rates:
            return amt * month_rates[cur]["usd"]
        return 0.0
    if target == "CNY":
        if cur in ("RMB", "CNY"):
            return amt
        if cur == "USD":
            usd = month_rates.get("USD")
            return amt * (usd["cny"] if usd and usd.get("cny") else 7.14)
        if cur in month_rates:
            return amt * month_rates[cur]["cny"]
        return 0.0
    return 0.0


def _aggregate_shop_name(name: Optional[str], collapse_eu: bool) -> str:
    """店铺名聚合(对齐 mwkj2 aggregateGroupName L134):shop 维度下非 UK 欧洲站合并为 '前缀-欧洲'。

    仅在 shop 下钻(collapse_eu=True)时生效;person/team/merchandising 维度原样返回。
    """
    if not name:
        return "未分配"
    if collapse_eu and "-" in name:
        parts = name.split("-")
        suffix = parts[-1].upper()
        prefix = "-".join(parts[:-1])
        if suffix != "UK" and suffix in _EU_SUFFIXES:
            return f"{prefix}-欧洲"
    return name






def fetch_persons(conn, sid_filter: Optional[List[str]]) -> List[Dict[str, Any]]:
    """负责人下拉 [{name, group_name}],只列 5 个 GROUP_LEADERS(展示维度)。

    store-scope:负责人选项随可见店铺收敛——只列"可见店铺所属负责人"(L1b)。
    sid_filter is None(admin)→ 全部 5 人;非空 → 仅其 sid 命中的负责人;[] 调用方短路。
    """
    params: Dict[str, Any] = {}
    leader_ph = ",".join([f":g{i}" for i in range(len(GROUP_LEADERS))])
    for i, v in enumerate(GROUP_LEADERS):
        params[f"g{i}"] = v
    sid_clause = _sid_in_clause(sid_filter, params, col="sid", prefix="p")
    rows = conn.execute(text(f"""
        SELECT DISTINCT person_in_charge AS name, Marketing_Team AS group_name
        FROM amz_shop_list
        WHERE person_in_charge IN ({leader_ph})
          {sid_clause}
        ORDER BY person_in_charge
    """), params).mappings().all()
    return [
        {"name": r["name"], "group_name": r["group_name"] or "", "bucket": team_bucket(r["group_name"])}
        for r in rows if r["name"]
    ]


def _person_group_bucket(conn, person: Optional[str], sid_filter: Optional[List[str]]) -> str:
    """判定某负责人(或当前 scope)名下店铺所属组 → 'jp'/'ph'(KPI 卡库存口径用,L1)。

    对齐 mwkj2 /listing-count L877:取该 person 任一店铺 Marketing_Team,命中 JP_GROUPS=精铺。
    person=None / 'all' → 看可见店铺中精铺/铺货谁占多数(平票偏铺货,与库存模块一致)。
    """
    params: Dict[str, Any] = {}
    where = "Marketing_Team IS NOT NULL AND Marketing_Team <> ''"
    if person and person != "all":
        params["person"] = person
        where += " AND person_in_charge = :person"
    where += _sid_in_clause(sid_filter, params, col="sid", prefix="b")
    rows = conn.execute(text(f"""
        SELECT Marketing_Team AS team, COUNT(*) AS cnt
        FROM amz_shop_list WHERE {where}
        GROUP BY Marketing_Team
    """), params).mappings().all()
    jp = sum(_to_int(r["cnt"]) for r in rows if team_bucket(r["team"]) == "jp")
    ph = sum(_to_int(r["cnt"]) for r in rows if team_bucket(r["team"]) != "jp")
    return "jp" if jp > ph else "ph"







def _gmv_one_window(
    conn,
    start: str,
    end: str,
    person: Optional[str],
    sid_filter: Optional[List[str]],
    rate_map,
) -> Dict[str, float]:
    """See the collaboration README for environment and data scope."""
    
    ps: Dict[str, Any] = {"start": start, "end": end}
    person_clause_s = ""
    if person and person != "all":
        ps["person"] = person
        person_clause_s = " AND sale_all.Person_in_charge = :person"
    sid_clause_s = _sid_in_clause(sid_filter, ps, col="sale_all.sid", prefix="ss")
    sales_rows = conn.execute(text(f"""
        SELECT sale_all.currency AS c, YEAR(order_time) AS y, MONTH(order_time) AS m,
               SUM(Revenue) AS rev, SUM(Sales) AS vol
        FROM sale_all
        WHERE order_time >= :start AND order_time <= :end
          {person_clause_s}
          {sid_clause_s}
        GROUP BY sale_all.currency, YEAR(order_time), MONTH(order_time)
    """), ps).mappings().all()

    
    pm: Dict[str, Any] = {"start": start, "end": end}
    person_clause_m = ""
    if person and person != "all":
        pm["person"] = person
        person_clause_m = " AND s.person_in_charge = :person"
    sid_clause_m = _sid_in_clause(sid_filter, pm, col="m.sid", prefix="ms")
    profit_rows = conn.execute(text(f"""
        SELECT m.Currency AS c, YEAR(m.datetime) AS y, MONTH(m.datetime) AS m_,
               SUM(m.Gross_profit) AS p
        FROM margin m
        LEFT JOIN amz_shop_list s ON m.sid = s.sid
        WHERE m.datetime >= :start AND m.datetime <= :end
          {person_clause_m}
          {sid_clause_m}
        GROUP BY m.Currency, YEAR(m.datetime), MONTH(m.datetime)
    """), pm).mappings().all()

    usd = cny = vol = profit_cny = 0.0
    for r in sales_rows:
        rev = _to_float(r["rev"])
        y, m = r["y"], r["m"]
        usd += convert_currency(rev, r["c"], "USD", rate_map, y, m)
        cny += convert_currency(rev, r["c"], "CNY", rate_map, y, m)
        vol += _to_int(r["vol"])
    for r in profit_rows:
        profit_cny += convert_currency(_to_float(r["p"]), r["c"] or "CNY", "CNY", rate_map, r["y"], r["m_"])
    return {"usd": usd, "cny": cny, "vol": vol, "profit_cny": profit_cny}


def _avg_daily_sales_7d(
    conn, person: Optional[str], sid_filter: Optional[List[str]]
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    end_d = date.today() - timedelta(days=1)
    start_d = end_d - timedelta(days=6)
    p_end = start_d - timedelta(days=1)
    p_start = p_end - timedelta(days=6)

    def _sum(s: date, e: date) -> int:
        params: Dict[str, Any] = {
            "start": f"{s.strftime('%Y-%m-%d')} 00:00:00",
            "end": f"{e.strftime('%Y-%m-%d')} 23:59:59",
        }
        person_clause = ""
        if person and person != "all":
            params["person"] = person
            person_clause = " AND sale_all.Person_in_charge = :person"
        sid_clause = _sid_in_clause(sid_filter, params, col="sale_all.sid", prefix="d")
        row = conn.execute(text(f"""
            SELECT SUM(Sales) AS total FROM sale_all
            WHERE order_time >= :start AND order_time <= :end
              {person_clause}
              {sid_clause}
        """), params).mappings().first()
        return _to_int(row["total"]) if row else 0

    total = _sum(start_d, end_d)
    prev_total = _sum(p_start, p_end)
    avg = round(total / 7.0, 1)
    prev_avg = round(prev_total / 7.0, 1)
    return {
        "avg_daily_sales": avg,
        "prev_avg_daily_sales": prev_avg,
        "growth": _growth_pct(avg, prev_avg),
        "start": start_d.strftime("%Y-%m-%d"),
        "end": end_d.strftime("%Y-%m-%d"),
    }


def _listing_or_inventory(
    conn, person: Optional[str], group_bucket: str, sid_filter: Optional[List[str]]
) -> Dict[str, Any]:
    """KPI 卡4:组感知库存口径(对齐 mwkj2 /listing-count L865)。

    精铺(jp)→ 返回 FBA 库存件数(6 项和,Store_status 正常);count_type='inventory'。
    铺货(ph)→ 返回在售链接数(afn_fulfillable_quantity>0)+ 库存件数(算周转);count_type='listing'。
    group_bucket 由 _person_group_bucket 判定(L1 按组动态)。store-scope 走 sid IN(...)。
    """
    if group_bucket == "jp":
        
        params: Dict[str, Any] = {}
        person_clause = ""
        if person and person != "all":
            params["person"] = person
            person_clause = " AND s.person_in_charge = :person"
        sid_clause = _sid_in_clause(sid_filter, params, col="f.sid", prefix="i")
        row = conn.execute(text(f"""
            SELECT SUM(
                CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
                CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
                CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)
            ) AS total
            FROM fba f
            INNER JOIN amz_shop_list s ON f.sid = s.sid
            WHERE s.Store_status LIKE '%正常%'
              {person_clause}
              {sid_clause}
        """), params).mappings().first()
        inv = _to_int(row["total"]) if row else 0
        return {"count": inv, "count_type": "inventory", "inventory": inv}

    
    pl: Dict[str, Any] = {}
    person_clause_l = ""
    if person and person != "all":
        pl["person"] = person
        person_clause_l = " AND s.person_in_charge = :person"
    sid_clause_l = _sid_in_clause(sid_filter, pl, col="l.sid", prefix="l")
    lrow = conn.execute(text(f"""
        SELECT COUNT(*) AS cnt
        FROM listing l
        LEFT JOIN amz_shop_list s ON l.sid = s.sid
        WHERE l.afn_fulfillable_quantity > 0
          {person_clause_l}
          {sid_clause_l}
    """), pl).mappings().first()
    listing_count = _to_int(lrow["cnt"]) if lrow else 0

    pi: Dict[str, Any] = {}
    person_clause_i = ""
    if person and person != "all":
        pi["person"] = person
        person_clause_i = " AND s.person_in_charge = :person"
    sid_clause_i = _sid_in_clause(sid_filter, pi, col="f.sid", prefix="fi")
    irow = conn.execute(text(f"""
        SELECT SUM(
            CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
            CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
            CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)
        ) AS total
        FROM fba f
        INNER JOIN amz_shop_list s ON f.sid = s.sid
        WHERE s.Store_status LIKE '%正常%'
          {person_clause_i}
          {sid_clause_i}
    """), pi).mappings().first()
    inv = _to_int(irow["total"]) if irow else 0
    return {"count": listing_count, "count_type": "listing", "inventory": inv}


def fetch_summary(
    conn,
    person: Optional[str],
    group: str,
    sid_filter: Optional[List[str]],
) -> Dict[str, Any]:
    """顶部 5 KPI 卡(当月 vs 上月同期)。合并 /gmv + /avg-daily-sales-7days + /listing-count。

    group(jp|ph|all)只影响 KPI 卡4 库存口径的回退判定;person 指定时以 person 名下组为准(L1)。
    返回:gmv_usd/gmv_cny/total_sales/total_profit_cny + 各自 growth + avg_daily_7d + 库存/在售。
    """
    rng = parse_month_to_date_range()
    rate_map = fetch_exchange_rates(conn, [rng["year"], rng["prev_year"]])

    curr = _gmv_one_window(conn, rng["curr_start"], rng["curr_end"], person, sid_filter, rate_map)
    prev = _gmv_one_window(conn, rng["prev_start"], rng["prev_end"], person, sid_filter, rate_map)

    avg7 = _avg_daily_sales_7d(conn, person, sid_filter)

    
    if group in ("jp", "ph"):
        bucket = group
    else:
        bucket = _person_group_bucket(conn, person, sid_filter)
    stock = _listing_or_inventory(conn, person, bucket, sid_filter)

    usd_to_cny = ((rate_map.get(rng["year"], {}) or {}).get(rng["month"], {}) or {}).get("USD", {})
    return {
        "year": rng["year"], "month": rng["month"],
        "gmv_usd": round(curr["usd"], 2),
        "gmv_cny": round(curr["cny"], 0),
        "total_sales": int(curr["vol"]),
        "total_profit_cny": round(curr["profit_cny"], 0),
        "gmv_growth": _growth_pct(curr["usd"], prev["usd"]),
        "sales_growth": _growth_pct(curr["vol"], prev["vol"]),
        "profit_growth": _growth_pct(curr["profit_cny"], prev["profit_cny"]),
        "avg_daily_sales": avg7["avg_daily_sales"],
        "avg_daily_sales_growth": avg7["growth"],
        "avg_daily_sales_range": {"start": avg7["start"], "end": avg7["end"]},
        "stock_count": stock["count"],
        "stock_count_type": stock["count_type"],   
        "inventory": stock["inventory"],
        "group_bucket": bucket,
        "usd_to_cny_rate": usd_to_cny.get("cny") or 7.14,
    }


def empty_summary() -> Dict[str, Any]:
    """无可见店铺时的零值结构(绝不发裸查)。"""
    rng = parse_month_to_date_range()
    return {
        "year": rng["year"], "month": rng["month"],
        "gmv_usd": 0.0, "gmv_cny": 0.0, "total_sales": 0, "total_profit_cny": 0.0,
        "gmv_growth": 0.0, "sales_growth": 0.0, "profit_growth": 0.0,
        "avg_daily_sales": 0.0, "avg_daily_sales_growth": 0.0,
        "avg_daily_sales_range": {"start": "", "end": ""},
        "stock_count": 0, "stock_count_type": "listing", "inventory": 0,
        "group_bucket": "ph", "usd_to_cny_rate": 7.14,
    }






def fetch_by_group(
    conn,
    metric: str,            
    dimension: str,         
    person: Optional[str],
    group: str,
    start: Optional[str],
    end: Optional[str],
    sid_filter: Optional[List[str]],
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    rng = parse_explicit_range(start, end)
    
    effective_dim = dimension
    if person and person != "all":
        effective_dim = "shop"
    collapse_eu = effective_dim == "shop"

    if metric == "profit":
        return _profit_by_group(conn, effective_dim, person, group, rng, sid_filter, collapse_eu)
    return _gmv_by_group(conn, effective_dim, person, group, rng, sid_filter, collapse_eu)


def _group_select_expr(dimension: str, table_alias_sale: bool) -> str:
    """返回分组列表达式。

    sale 侧(table_alias_sale=True):person→Person_in_charge;shop→sale_all.shop_name;
        merchandising→s.Merchandising;默认→`group`。
    margin 侧:person→s.person_in_charge;shop→m.shop;merchandising→s.Merchandising;默认→m.`group`。
    """
    if table_alias_sale:
        if dimension == "person":
            return "Person_in_charge"
        if dimension == "shop":
            return "sale_all.shop_name"
        if dimension == "merchandising":
            return "s.Merchandising"
        return "`group`"
    if dimension == "person":
        return "s.person_in_charge"
    if dimension == "shop":
        return "m.shop"
    if dimension == "merchandising":
        return "s.Merchandising"
    return "m.`group`"


def _gmv_by_group(conn, dimension, person, group, rng, sid_filter, collapse_eu):
    """销售额占比(sale_all → USD)。"""
    params: Dict[str, Any] = {"start": rng["start"], "end": rng["end"]}
    group_expr = _group_select_expr(dimension, table_alias_sale=True)
    need_join = dimension == "merchandising"
    join_sql = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if need_join else ""

    cond = ""
    if person and person != "all":
        params["person"] = person
        cond += " AND Person_in_charge = :person"
    elif group == "jp":
        ph = ",".join([f":jp{i}" for i in range(len(JP_GROUPS))])
        for i, v in enumerate(JP_GROUPS):
            params[f"jp{i}"] = v
        cond += f" AND `group` IN ({ph})"
    elif group == "ph":
        ph = ",".join([f":ph{i}" for i in range(len(PH_GROUPS))])
        for i, v in enumerate(PH_GROUPS):
            params[f"ph{i}"] = v
        cond += f" AND `group` IN ({ph})"
    cond += _sid_in_clause(sid_filter, params, col="sale_all.sid", prefix="g")

    rows = conn.execute(text(f"""
        SELECT {group_expr} AS group_name, sale_all.currency AS c,
               YEAR(order_time) AS y, MONTH(order_time) AS m, SUM(Revenue) AS rev
        FROM sale_all {join_sql}
        WHERE order_time >= :start AND order_time <= :end
          {cond}
        GROUP BY group_name, sale_all.currency, YEAR(order_time), MONTH(order_time)
    """), params).mappings().all()

    rate_map = fetch_exchange_rates(conn, [r["y"] for r in rows])
    acc: Dict[str, float] = {}
    bucket_of: Dict[str, str] = {}
    for r in rows:
        name = _aggregate_shop_name(r["group_name"], collapse_eu) if dimension == "shop" else (r["group_name"] or "未分配")
        usd = convert_currency(_to_float(r["rev"]), r["c"], "USD", rate_map, r["y"], r["m"])
        acc[name] = acc.get(name, 0.0) + usd
        if dimension in ("person", "merchandising", "shop") and name not in bucket_of:
            bucket_of[name] = team_bucket(r["group_name"]) if dimension != "shop" else "other"
    return _finalize_pie(acc, bucket_of, dimension)


def _profit_by_group(conn, dimension, person, group, rng, sid_filter, collapse_eu):
    """See the collaboration README for environment and data scope."""
    params: Dict[str, Any] = {"start": rng["start"], "end": rng["end"]}
    group_expr = _group_select_expr(dimension, table_alias_sale=False)

    cond = ""
    if person and person != "all":
        params["person"] = person
        cond += " AND s.person_in_charge = :person"
    elif group == "jp":
        ph = ",".join([f":jp{i}" for i in range(len(JP_GROUPS))])
        for i, v in enumerate(JP_GROUPS):
            params[f"jp{i}"] = v
        cond += f" AND m.`group` IN ({ph})"
    elif group == "ph":
        ph = ",".join([f":ph{i}" for i in range(len(PH_GROUPS))])
        for i, v in enumerate(PH_GROUPS):
            params[f"ph{i}"] = v
        cond += f" AND m.`group` IN ({ph})"
    cond += _sid_in_clause(sid_filter, params, col="m.sid", prefix="g")

    rows = conn.execute(text(f"""
        SELECT {group_expr} AS group_name, m.Currency AS c,
               YEAR(m.datetime) AS y, MONTH(m.datetime) AS m_, SUM(m.Gross_profit) AS p
        FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
        WHERE m.datetime >= :start AND m.datetime <= :end
          {cond}
        GROUP BY group_name, m.Currency, YEAR(m.datetime), MONTH(m.datetime)
    """), params).mappings().all()

    rate_map = fetch_exchange_rates(conn, [r["y"] for r in rows])
    acc: Dict[str, float] = {}
    bucket_of: Dict[str, str] = {}
    for r in rows:
        name = _aggregate_shop_name(r["group_name"], collapse_eu) if dimension == "shop" else (r["group_name"] or "未分配")
        cny = convert_currency(_to_float(r["p"]), r["c"] or "CNY", "CNY", rate_map, r["y"], r["m_"])
        acc[name] = acc.get(name, 0.0) + cny
        if dimension in ("person", "merchandising") and name not in bucket_of:
            bucket_of[name] = team_bucket(r["group_name"])
    return _finalize_pie(acc, bucket_of, dimension)


def _finalize_pie(acc: Dict[str, float], bucket_of: Dict[str, str], dimension: str) -> List[Dict[str, Any]]:
    """组装饼图数据:过滤 '迈为',倒序;带 bucket 供前端组感知上色(L1c)。"""
    out = [
        {"name": name, "value": round(value, 2), "bucket": bucket_of.get(name, "other")}
        for name, value in acc.items()
        if name and name != "迈为"
    ]
    out.sort(key=lambda x: x["value"], reverse=True)
    return out






def fetch_by_category(
    conn,
    person: Optional[str],
    group: str,
    start: Optional[str],
    end: Optional[str],
    sid_filter: Optional[List[str]],
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    rng = parse_explicit_range(start, end)
    params: Dict[str, Any] = {"start": rng["start"], "end": rng["end"]}
    need_join = False
    cond = ""
    if person and person != "all":
        params["person"] = person
        cond += " AND person_in_charge = :person"
    elif group == "jp":
        ph = ",".join([f":jp{i}" for i in range(len(JP_GROUPS))])
        for i, v in enumerate(JP_GROUPS):
            params[f"jp{i}"] = v
        cond += f" AND `group` IN ({ph})"
    elif group == "ph":
        ph = ",".join([f":ph{i}" for i in range(len(PH_GROUPS))])
        for i, v in enumerate(PH_GROUPS):
            params[f"ph{i}"] = v
        cond += f" AND `group` IN ({ph})"
    cond += _sid_in_clause(sid_filter, params, col="sale_all.sid", prefix="c")
    join_sql = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if need_join else ""

    rows = conn.execute(text(f"""
        SELECT seller_category, sale_all.currency AS c,
               YEAR(order_time) AS y, MONTH(order_time) AS m, SUM(Revenue) AS rev
        FROM sale_all {join_sql}
        WHERE order_time >= :start AND order_time <= :end
          {cond}
        GROUP BY seller_category, sale_all.currency, YEAR(order_time), MONTH(order_time)
    """), params).mappings().all()

    rate_map = fetch_exchange_rates(conn, [r["y"] for r in rows])
    mapping_dict = _fetch_category_mapping(conn)
    cat_map: Dict[str, float] = {}
    for r in rows:
        cat = _normalize_category(r["seller_category"], mapping_dict)
        usd = convert_currency(_to_float(r["rev"]), r["c"], "USD", rate_map, r["y"], r["m"])
        cat_map[cat] = cat_map.get(cat, 0.0) + usd
    out = [{"name": n, "value": round(v, 2)} for n, v in cat_map.items()]
    out.sort(key=lambda x: x["value"], reverse=True)
    return out[:10]


def _fetch_category_mapping(conn) -> Dict[str, str]:
    """category_mapping: original_category → unified_chinese(对齐 mwkj2 getGlobalMappings)。"""
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}


def _normalize_category(raw: Optional[str], mapping_dict: Dict[str, str]) -> str:
    """See the collaboration README for environment and data scope."""
    cat = (raw or "").strip()
    if not cat:
        return "未分类"
    if cat.startswith("["):
        inner = cat.strip("[]")
        cat = inner.split(",")[0].strip().strip('"').strip("'")
    else:
        cat = cat.replace("[", "").replace("]", "").replace('"', "")
    if " in " in cat:
        cat = cat.split(" in ")[-1].strip()
    if " en " in cat:
        cat = cat.split(" en ")[-1].strip()
    if cat in mapping_dict:
        cat = mapping_dict[cat]
    return cat or "未分类"
