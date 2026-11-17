"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

from sqlalchemy import text


from restock_board.queries import translate_portal_names_to_sids  # noqa: F401  (re-export 供 router import)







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


def is_jp_team(marketing_team: Optional[str]) -> bool:
    """该组是否精铺(jp)。在售/库存双模式判定用(L1)。"""
    return (marketing_team or "").strip() in _JP_SET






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


def _growth(cur: float, prev: float) -> float:
    """环比:prev<=0 → 0;否则 (cur-prev)/prev*100,保留 1 位。对齐 mwkj2 growth()。"""
    if prev is None or prev <= 0:
        return 0.0
    return round((cur - prev) / prev * 100, 1)






def _sid_in_clause(
    sid_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str = "sid",
    prefix: str = "s",
) -> str:
    """返回形如 ' AND sa.sid IN (:s0,:s1)' 的片段并写入 params。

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






def _yesterday() -> date:
    return date.today() - timedelta(days=1)


def _month_first(d: date) -> date:
    return d.replace(day=1)


def _prev_month_first(d: date) -> date:
    """上月 1 日。"""
    if d.month == 1:
        return date(d.year - 1, 12, 1)
    return date(d.year, d.month - 1, 1)


def _safe_same_day(year: int, month: int, day: int) -> date:
    """构造 year-month-day;若该月没有 day(如 31)则钳到月末。"""
    for dd in (day, 30, 29, 28):
        try:
            return date(year, month, dd)
        except ValueError:
            continue
    return date(year, month, 28)


def _fmt(d: date, end: bool = False) -> str:
    """date → 'YYYY-MM-DD 00:00:00' / ' 23:59:59'。"""
    return d.strftime("%Y-%m-%d") + (" 23:59:59" if end else " 00:00:00")


def _minus_one_year(d: date) -> date:
    """去年同日;闰年 2/29 → 去年 2/28(replace 会抛 ValueError,钳到 28)。"""
    try:
        return d.replace(year=d.year - 1)
    except ValueError:
        return d.replace(year=d.year - 1, day=28)






_KEYWORD_RULES = [
    (["狗", "猫", "宠物", "绝育服", "牵引", "狗背", "冰垫", "冰丝垫", "冰凉背心", "冰丝凉席",
      "降温围脖", "生理裙", "零食包", "尾巴保护", "安抚头套", "狗爪", "波浪形冰丝",
      "pet", "dog", "cat"], "宠物用品"),
    (["派对", "装扮", "套装", "配饰", "服饰", "头箍", "发箍", "耳环", "项链", "手环", "手链",
      "眼镜", "太阳镜", "假发", "斗篷", "蓬蓬裙", "裙子", "手套", "袜子", "袖套", "领结", "领带",
      "帽子", "头巾", "方巾", "翅膀", "皇冠", "面具", "嬉皮", "牛仔", "海盗", "1920", "摇滚",
      "埃及", "女巫", "强盗", "蜜蜂", "夏威夷", "救生员", "新娘", "毕业", "婚礼", "单身", "tutu"], "玩具和游戏"),
    (["气球", "蛋糕装饰", "蛋糕摆件", "贴纸", "泡泡棒", "钥匙扣", "礼物套装", "硅胶手环",
      "足球派对", "沙滩玩具", "玩具", "摆件"], "玩具和游戏"),
    (["抱枕", "挡风玻璃", "清洗套装", "DIY", "窗帘", "收纳", "挂钩", "理线器", "电缆夹",
      "遥控器", "开罐器"], "家居与厨房"),
    (["化妆包", "卸妆", "穿戴甲", "美甲", "粉扑", "修眉"], "美妆"),
    (["臂章", "戒指调节", "修正", "胶带", "文件夹", "缝针", "储针"], "文具与办公"),
    (["腰包", "手拿包", "编织包"], "时尚"),
    (["发夹", "发饰", "发簪", "盘发", "发梳", "造型梳", "丝巾", "袖扣"], "时尚"),
]


def _match_keyword_cat(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    for keywords, cat in _KEYWORD_RULES:
        for kw in keywords:
            if kw in name:
                return cat
    return None


def _fetch_category_mapping(conn) -> Dict[str, str]:
    """category_mapping: original_category → unified_chinese(全局映射,与 mwkj2 一致)。"""
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}


def _normalize_category(raw: Optional[str], mapping_dict: Dict[str, str],
                        product_name: Optional[str] = None) -> str:
    """seller_category 原始值 → 统一中文类目(照搬 mwkj2 sales-by-category 解析链)。

    去 [ ] " → 取 JSON 首元素 → ' in ' / ' en ' 取末段 → category_mapping 映射
    → 仍「未分类」时按商品名关键词兜底。返回 '未分类' 表示无法归类。
    """
    cat = (raw or "").strip()
    if not cat:
        return _match_keyword_cat(product_name) or "未分类"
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
    if not cat or cat == "未分类":
        return _match_keyword_cat(product_name) or "未分类"
    return cat






def _agg_sales_usd(conn, start: str, end: str, sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """sale_all 某窗口:销量(件)+ 销售额 USD(monthly_exchange_rate LEFT JOIN)。"""
    p: Dict[str, Any] = {"start": start, "end": end}
    where = "sa.order_time >= :start AND sa.order_time <= :end" + _sid_in_clause(
        sid_filter, p, col="sa.sid", prefix="s"
    )
    row = conn.execute(text(f"""
        SELECT
            COALESCE(SUM(sa.Sales), 0) AS qty,
            COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS gmv_usd
        FROM sale_all sa
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(sa.currency, 'USD')
           AND er.year = YEAR(sa.order_time)
           AND er.month = MONTH(sa.order_time)
        WHERE {where}
    """), p).mappings().first()
    return {
        "qty": _to_int(row["qty"]) if row else 0,
        "gmv_usd": _to_float(row["gmv_usd"]) if row else 0.0,
    }


def _agg_profit_usd(conn, start: str, end: str, sid_filter: Optional[List[str]]) -> float:
    """margin 某窗口:毛利 USD(币种优先 m.Currency,缺失 'USD';monthly_exchange_rate LEFT JOIN)。

    与门户 ads-overview 同款 —— 利润也以 USD 展示(rate_to_usd),解决 L3-vs-mwkj2 CNY 分歧。
    """
    p: Dict[str, Any] = {"start": start, "end": end}
    where = "m.datetime >= :start AND m.datetime <= :end" + _sid_in_clause(
        sid_filter, p, col="m.sid", prefix="m"
    )
    row = conn.execute(text(f"""
        SELECT COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd
        FROM margin m
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(m.Currency, 'USD')
           AND er.year = YEAR(m.datetime)
           AND er.month = MONTH(m.datetime)
        WHERE {where}
    """), p).mappings().first()
    return _to_float(row["profit_usd"]) if row else 0.0






YTD_START = "2026-01-01 00:00:00"


def fetch_summary(conn, sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """E1:合并 mwkj2 /gmv + /gmv-cumulative + /avg-daily-sales-7days + /listing-count。

    返回 { kpi:{...}, ytd:{...} }。所有金额 USD;销量件数不换算。
    """
    yest = _yesterday()

    
    cur_start = _fmt(_month_first(yest))
    cur_end = _fmt(yest, end=True)
    pm_first = _prev_month_first(yest)
    prev_start = _fmt(pm_first)
    prev_end = _fmt(_safe_same_day(pm_first.year, pm_first.month, yest.day), end=True)

    cur_sales = _agg_sales_usd(conn, cur_start, cur_end, sid_filter)
    prev_sales = _agg_sales_usd(conn, prev_start, prev_end, sid_filter)
    cur_profit = _agg_profit_usd(conn, cur_start, cur_end, sid_filter)
    prev_profit = _agg_profit_usd(conn, prev_start, prev_end, sid_filter)

    
    a7_end = _fmt(yest, end=True)
    a7_start = _fmt(yest - timedelta(days=6))
    b7_end = _fmt(yest - timedelta(days=7), end=True)
    b7_start = _fmt(yest - timedelta(days=13))
    cur7 = _agg_sales_usd(conn, a7_start, a7_end, sid_filter)["qty"]
    prev7 = _agg_sales_usd(conn, b7_start, b7_end, sid_filter)["qty"]
    avg_daily_7d = round(cur7 / 7.0, 1)
    prev_avg_daily_7d = round(prev7 / 7.0, 1)

    
    dual = _fetch_listing_inventory_dual(conn, sid_filter)

    
    ytd = _fetch_ytd(conn, sid_filter, _fmt(yest, end=True))

    kpi = {
        "gmv_usd": round(cur_sales["gmv_usd"], 2),
        "gmv_growth": _growth(cur_sales["gmv_usd"], prev_sales["gmv_usd"]),
        "sales_qty": cur_sales["qty"],
        "sales_growth": _growth(cur_sales["qty"], prev_sales["qty"]),
        "avg_daily_sales_7d": avg_daily_7d,
        "avg_daily_sales_7d_growth": _growth(avg_daily_7d, prev_avg_daily_7d),
        "profit_usd": round(cur_profit, 2),
        "profit_growth": _growth(cur_profit, prev_profit),
        
        "listing_count": dual["listing_count"],
        "inventory": dual["inventory"],
        "inventory_turnover_7d": dual["inventory_turnover_7d"],
        "has_jp": dual["has_jp"],
        "has_ph": dual["has_ph"],
        "month": yest.month,
        "year": yest.year,
    }
    return {"kpi": kpi, "ytd": ytd}


def _fetch_listing_inventory_dual(conn, sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """组感知「在售链接 vs FBA 库存」双模式(对齐 mwkj2 /listing-count,但按 scope 内每店组动态)。

    mwkj2 按单一运营组 LIMIT 1 判 → 门户改为:scope 内任一精铺店 → 给 inventory(FBA 库存 +
    7d 周转);任一铺货店 → 给 listing_count(在售链接数)。返回两值都算,前端按 has_jp/has_ph
    决定卡片标题。严禁照搬硬编码 JP_MERCHANDISERS / PH_MERCHANDISERS 运营名单。

    - listing_count = 铺货店 afn_fulfillable_quantity > 0 的在售链接数
    - inventory     = 精铺店 fba 6 项和(Store_status 正常)
    - inventory_turnover_7d = 精铺店近 7d 销量 / 7 / inventory(可售天数倒数,粗算周转)
    """
    
    p0: Dict[str, Any] = {}
    where = "1=1" + _sid_in_clause(sid_filter, p0, col="sid", prefix="t")
    rows = conn.execute(text(f"""
        SELECT sid, Marketing_Team FROM amz_shop_list WHERE {where}
    """), p0).mappings().all()
    jp_sids = [str(r["sid"]) for r in rows if is_jp_team(r["Marketing_Team"]) and r["sid"] is not None]
    ph_sids = [str(r["sid"]) for r in rows if not is_jp_team(r["Marketing_Team"]) and r["sid"] is not None]
    has_jp = len(jp_sids) > 0
    has_ph = len(ph_sids) > 0

    listing_count = 0
    inventory = 0
    turnover = 0.0

    
    if ph_sids:
        pp: Dict[str, Any] = {}
        ph_clause = _sid_in_clause(ph_sids, pp, col="l.sid", prefix="p")
        r = conn.execute(text(f"""
            SELECT COUNT(*) AS cnt
            FROM listing l
            WHERE CAST(COALESCE(l.afn_fulfillable_quantity, 0) AS UNSIGNED) > 0
              {ph_clause}
        """), pp).mappings().first()
        listing_count = _to_int(r["cnt"]) if r else 0

    
    if jp_sids:
        pj: Dict[str, Any] = {}
        jp_clause = _sid_in_clause(jp_sids, pj, col="f.sid", prefix="j")
        r = conn.execute(text(f"""
            SELECT SUM(
                CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
                CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
                CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)
            ) AS total
            FROM fba f
            INNER JOIN amz_shop_list s ON f.sid = s.sid
            WHERE s.Store_status LIKE '%正常%'
              {jp_clause}
        """), pj).mappings().first()
        inventory = _to_int(r["total"]) if r else 0

        
        yest = _yesterday()
        s7 = _agg_sales_usd(conn, _fmt(yest - timedelta(days=6)), _fmt(yest, end=True), jp_sids)["qty"]
        if inventory > 0:
            avg_daily = s7 / 7.0
            turnover = round(avg_daily * 30 / inventory, 3) if avg_daily > 0 else 0.0

    return {
        "listing_count": listing_count,
        "inventory": inventory,
        "inventory_turnover_7d": turnover,
        "has_jp": has_jp,
        "has_ph": has_ph,
    }


def _fetch_ytd(conn, sid_filter: Optional[List[str]], end: str) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    ps: Dict[str, Any] = {"start": YTD_START, "end": end}
    s_scope = _sid_in_clause(sid_filter, ps, col="sa.sid", prefix="s")
    srow = conn.execute(text(f"""
        SELECT
            COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS gmv_usd,
            COALESCE(SUM(sa.Sales), 0) AS qty
        FROM sale_all sa
        JOIN amz_shop_list s ON sa.sid = s.sid
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(sa.currency, 'USD')
           AND er.year = YEAR(sa.order_time)
           AND er.month = MONTH(sa.order_time)
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          AND (s.Store_status IS NULL OR s.Store_status != '授权异常')
          {s_scope}
    """), ps).mappings().first()

    
    pm: Dict[str, Any] = {"start": YTD_START, "end": end}
    m_scope = _sid_in_clause(sid_filter, pm, col="m.sid", prefix="m")
    mrow = conn.execute(text(f"""
        SELECT COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd
        FROM margin m
        JOIN amz_shop_list s ON m.sid = s.sid
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(m.Currency, 'USD')
           AND er.year = YEAR(m.datetime)
           AND er.month = MONTH(m.datetime)
        WHERE m.datetime >= :start AND m.datetime <= :end
          AND (s.Store_status IS NULL OR s.Store_status != '授权异常')
          {m_scope}
    """), pm).mappings().first()

    return {
        "cum_gmv_usd": round(_to_float(srow["gmv_usd"]) if srow else 0.0, 2),
        "cum_sales_qty": _to_int(srow["qty"]) if srow else 0,
        "cum_profit_usd": round(_to_float(mrow["profit_usd"]) if mrow else 0.0, 2),
        "start_date": "2026-01-01",
        "end_date": end[:10],
    }






def _rankings_window(period: str) -> Tuple[str, str]:
    """period → (start, end) 字符串窗口。

    yesterday → 昨日单日;last_week → [昨-6, 昨]。
    """
    yest = _yesterday()
    if period == "last_week":
        return _fmt(yest - timedelta(days=6)), _fmt(yest, end=True)
    return _fmt(yest), _fmt(yest, end=True)  


def fetch_rankings(
    conn,
    sid_filter: Optional[List[str]],
    period: str,
    dimension: str,
) -> Dict[str, Any]:
    """E2:合并 mwkj2 /yesterday-rankings + /last-week-rankings。

    dimension=shop → 按 sale_all.shop_name / margin.shop 聚合;
    dimension=team → 按 amz_shop_list.Marketing_Team 聚合(展示分组,L1b;其可见行先被 sid scope 夹)。
    三榜:销量(件)/ 销售额(USD)/ 利润(USD)。密度榜砍掉(store-scope 跨组语义混乱)。
    """
    start, end = _rankings_window(period)

    
    ps: Dict[str, Any] = {"start": start, "end": end}
    s_scope = _sid_in_clause(sid_filter, ps, col="sa.sid", prefix="s")
    if dimension == "team":
        
        sales_rows = conn.execute(text(f"""
            SELECT
                COALESCE(NULLIF(s.Marketing_Team, ''), '未分组') AS name,
                COALESCE(SUM(sa.Sales), 0) AS qty,
                COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS gmv_usd
            FROM sale_all sa
            JOIN amz_shop_list s ON sa.sid = s.sid
            LEFT JOIN monthly_exchange_rate er
                ON er.currency_code = COALESCE(sa.currency, 'USD')
               AND er.year = YEAR(sa.order_time) AND er.month = MONTH(sa.order_time)
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {s_scope}
            GROUP BY name
        """), ps).mappings().all()
    else:
        
        sales_rows = conn.execute(text(f"""
            SELECT
                COALESCE(NULLIF(sa.shop_name, ''), '未分配') AS name,
                COALESCE(SUM(sa.Sales), 0) AS qty,
                COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS gmv_usd
            FROM sale_all sa
            LEFT JOIN monthly_exchange_rate er
                ON er.currency_code = COALESCE(sa.currency, 'USD')
               AND er.year = YEAR(sa.order_time) AND er.month = MONTH(sa.order_time)
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {s_scope}
            GROUP BY name
        """), ps).mappings().all()

    
    pm: Dict[str, Any] = {"start": start, "end": end}
    m_scope = _sid_in_clause(sid_filter, pm, col="m.sid", prefix="m")
    if dimension == "team":
        profit_rows = conn.execute(text(f"""
            SELECT
                COALESCE(NULLIF(s.Marketing_Team, ''), '未分组') AS name,
                COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd
            FROM margin m
            JOIN amz_shop_list s ON m.sid = s.sid
            LEFT JOIN monthly_exchange_rate er
                ON er.currency_code = COALESCE(m.Currency, 'USD')
               AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE m.datetime >= :start AND m.datetime <= :end
              {m_scope}
            GROUP BY name
        """), pm).mappings().all()
    else:
        profit_rows = conn.execute(text(f"""
            SELECT
                COALESCE(NULLIF(m.shop, ''), '未分配') AS name,
                COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS profit_usd
            FROM margin m
            LEFT JOIN monthly_exchange_rate er
                ON er.currency_code = COALESCE(m.Currency, 'USD')
               AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE m.datetime >= :start AND m.datetime <= :end
              {m_scope}
            GROUP BY name
        """), pm).mappings().all()

    
    vol_map: Dict[str, int] = {}
    amt_map: Dict[str, float] = {}
    profit_map: Dict[str, float] = {}
    total_qty = 0
    total_amt = 0.0
    total_profit = 0.0
    for r in sales_rows:
        name = r["name"] or "未分配"
        if name == "迈为":
            continue
        q = _to_int(r["qty"])
        a = _to_float(r["gmv_usd"])
        vol_map[name] = vol_map.get(name, 0) + q
        amt_map[name] = amt_map.get(name, 0.0) + a
        total_qty += q
        total_amt += a
    for r in profit_rows:
        name = r["name"] or "未分配"
        if name == "迈为":
            continue
        pr = _to_float(r["profit_usd"])
        profit_map[name] = profit_map.get(name, 0.0) + pr
        total_profit += pr

    def _top(m: Dict[str, Any], rounder, desc: bool = True) -> List[Dict[str, Any]]:
        items = [{"name": k, "value": rounder(v)} for k, v in m.items()]
        items.sort(key=lambda x: x["value"], reverse=desc)
        return items

    return {
        "date": end[:10],
        "period": period,
        "dimension": dimension,
        "totals": {
            "sales_volume": total_qty,
            "sales_amount": round(total_amt, 2),
            "profit": round(total_profit, 2),
        },
        "rankings": {
            "sales_volume": _top(vol_map, lambda v: int(v)),
            "sales_amount": _top(amt_map, lambda v: round(v, 2)),
            
            "profit": _top(profit_map, lambda v: round(v, 2)),
        },
    }






def fetch_sku_anomaly(conn, sid_filter: Optional[List[str]]) -> List[Dict[str, Any]]:
    """E3:对齐 mwkj2 /shop-sku-anomaly。

    近 7d([昨-6,昨])vs 上 7d([昨-13,昨-7])父 ASIN 销量环比,按店铺分组,
    每店 declineProducts(Top3 跌)+ riseProducts(Top3 涨)。store-scope by sa.sid。
    门户简化:不做 mwkj2 的小站点合并(aggregateShopName),按原 shop_name 分组即可
    (store-scope 下店铺集已被 scope 收敛,跨站合并语义不再必要)。
    """
    yest = _yesterday()
    s1, e1 = _fmt(yest - timedelta(days=6)), _fmt(yest, end=True)            
    s2, e2 = _fmt(yest - timedelta(days=13)), _fmt(yest - timedelta(days=7), end=True)  

    p: Dict[str, Any] = {
        "s1": s1, "e1": e1, "s2": s2, "e2": e2,
        "win_start": s2, "win_end": e1,
    }
    scope = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="s")
    raw = conn.execute(text(f"""
        SELECT
            sa.shop_name AS shop,
            sa.sid AS sid,
            sa.ASIN AS child_asin,
            COALESCE(NULLIF(li.parent_asin, ''), sa.ASIN) AS parent_asin,
            COALESCE(li.local_name, li.item_name, '未知产品') AS product_name,
            li.small_image_url AS image_url,
            COALESCE(SUM(CASE WHEN sa.order_time >= :s1 AND sa.order_time <= :e1 THEN sa.Sales ELSE 0 END), 0) AS cur_sales,
            COALESCE(SUM(CASE WHEN sa.order_time >= :s2 AND sa.order_time <= :e2 THEN sa.Sales ELSE 0 END), 0) AS prev_sales
        FROM sale_all sa
        LEFT JOIN listing li ON sa.sid = li.sid AND sa.ASIN = li.asin
        WHERE sa.order_time >= :win_start AND sa.order_time <= :win_end
          {scope}
        GROUP BY sa.shop_name, sa.sid, sa.ASIN
        HAVING (cur_sales > 0 OR prev_sales > 0)
    """), p).mappings().all()

    
    shop_data: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for r in raw:
        shop = r["shop"] or "未分配"
        pa = r["parent_asin"]
        cur = _to_int(r["cur_sales"])
        prev = _to_int(r["prev_sales"])
        shop_acc = shop_data.setdefault(shop, {})
        acc = shop_acc.setdefault(pa, {
            "parent_asin": pa,
            "product_name": None,
            "image_url": None,
            "cur": 0,
            "prev": 0,
            "children": set(),
        })
        acc["cur"] += cur
        acc["prev"] += prev
        if not acc["product_name"] and r["product_name"]:
            acc["product_name"] = r["product_name"]
        if not acc["image_url"] and r["image_url"]:
            acc["image_url"] = r["image_url"]
        if r["child_asin"]:
            acc["children"].add(r["child_asin"])

    result: List[Dict[str, Any]] = []
    for shop in sorted(shop_data.keys()):
        items = []
        for acc in shop_data[shop].values():
            growth = round((acc["cur"] - acc["prev"]) / acc["prev"] * 100, 1) if acc["prev"] > 0 else 0.0
            items.append({
                "parent_asin": acc["parent_asin"],
                "product_name": acc["product_name"] or "未知产品",
                "image_url": acc["image_url"] or "",
                "variant_count": len(acc["children"]) or 1,
                "current_sales": acc["cur"],
                "prev_sales": acc["prev"],
                "growth": growth,
            })
        
        cur_total = sum(x["current_sales"] for x in items)
        prev_total_all = sum(x["prev_sales"] for x in items)
        if prev_total_all <= 0:
            continue
        
        comparable = [x for x in items if x["prev_sales"] > 0]
        comparable.sort(key=lambda x: x["prev_sales"], reverse=True)
        head = comparable[:10]
        decline = sorted([x for x in head if x["growth"] < 0], key=lambda x: x["growth"])[:3]
        rise = sorted([x for x in head if x["growth"] > 0], key=lambda x: x["growth"], reverse=True)[:3]
        if not decline and not rise:
            continue
        shop_growth = round((cur_total - prev_total_all) / prev_total_all * 100, 1)
        result.append({
            "shop": shop,
            "shopGrowth": shop_growth,
            "declineProducts": decline,
            "riseProducts": rise,
        })
    return result






def _charts_range(rng: str) -> Tuple[str, str]:
    """See the collaboration README for environment and data scope."""
    yest = _yesterday()
    if rng == "last_month":
        pm = _prev_month_first(yest)
        
        last_day = (_month_first(yest) - timedelta(days=1))
        return _fmt(pm), _fmt(last_day, end=True)
    if rng == "year":
        return YTD_START, _fmt(yest, end=True)
    
    return _fmt(_month_first(yest)), _fmt(yest, end=True)


def fetch_charts(conn, sid_filter: Optional[List[str]], rng: str) -> Dict[str, Any]:
    """E4:合并 mwkj2 /gmv-by-group(按店铺出饼)+ /profit-by-group + /daily-sales-trend + /sales-by-category。

    返回 { sales_by_shop[], profit_by_shop[], daily_trend[], category_bar[] }。
    全部金额 USD。category_bar 每项带组感知 health(L1c)。
    """
    start, end = _charts_range(rng)

    sales_by_shop = _charts_sales_by_shop(conn, sid_filter, start, end)
    profit_by_shop = _charts_profit_by_shop(conn, sid_filter, start, end)
    daily_trend = _charts_daily_trend(conn, sid_filter)
    category_bar = _charts_category_bar(conn, sid_filter, start, end)

    return {
        "range": rng,
        "sales_by_shop": sales_by_shop,
        "profit_by_shop": profit_by_shop,
        "daily_trend": daily_trend,
        "category_bar": category_bar,
    }


def _charts_sales_by_shop(conn, sid_filter, start, end) -> List[Dict[str, Any]]:
    """各店铺销售额占比(USD)。对齐 mwkj2 /gmv-by-group(shop 维度)。"""
    p: Dict[str, Any] = {"start": start, "end": end}
    scope = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="s")
    rows = conn.execute(text(f"""
        SELECT
            COALESCE(NULLIF(sa.shop_name, ''), '未分配') AS name,
            COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS value
        FROM sale_all sa
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(sa.currency, 'USD')
           AND er.year = YEAR(sa.order_time) AND er.month = MONTH(sa.order_time)
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {scope}
        GROUP BY name
    """), p).mappings().all()
    out = [{"name": r["name"], "value": round(_to_float(r["value"]), 2)}
           for r in rows if r["name"] != "迈为"]
    out.sort(key=lambda x: x["value"], reverse=True)
    return out


def _charts_profit_by_shop(conn, sid_filter, start, end) -> List[Dict[str, Any]]:
    """各店铺利润占比(USD)。对齐 mwkj2 /profit-by-group(shop 维度);利润改 USD。"""
    p: Dict[str, Any] = {"start": start, "end": end}
    scope = _sid_in_clause(sid_filter, p, col="m.sid", prefix="m")
    rows = conn.execute(text(f"""
        SELECT
            COALESCE(NULLIF(m.shop, ''), '未分配') AS name,
            COALESCE(SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)), 0) AS value
        FROM margin m
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(m.Currency, 'USD')
           AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
        WHERE m.datetime >= :start AND m.datetime <= :end
          {scope}
        GROUP BY name
    """), p).mappings().all()
    out = [{"name": r["name"], "value": round(_to_float(r["value"]), 2)}
           for r in rows if r["name"] != "迈为"]
    out.sort(key=lambda x: x["value"], reverse=True)
    return out


def _charts_daily_trend(conn, sid_filter) -> List[Dict[str, Any]]:
    """近 30 天销量趋势 + 去年同期(对齐 mwkj2 /daily-sales-trend)。

    固定窗口 [昨-29, 昨];销量件数不换算。今年 / 去年同日两条线。
    """
    yest = _yesterday()
    cur_start = _fmt(yest - timedelta(days=29))
    cur_end = _fmt(yest, end=True)
    ly_start = _fmt(_minus_one_year(yest - timedelta(days=29)))
    ly_end = _fmt(_minus_one_year(yest), end=True)

    def _daily_map(start: str, end: str) -> Dict[str, int]:
        p: Dict[str, Any] = {"start": start, "end": end}
        scope = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="s")
        rows = conn.execute(text(f"""
            SELECT DATE_FORMAT(sa.order_time, '%Y-%m-%d') AS d, COALESCE(SUM(sa.Sales), 0) AS total
            FROM sale_all sa
            WHERE sa.order_time >= :start AND sa.order_time <= :end
              {scope}
            GROUP BY sa.order_time
        """), p).mappings().all()
        return {r["d"]: _to_int(r["total"]) for r in rows}

    cur_map = _daily_map(cur_start, cur_end)
    ly_map = _daily_map(ly_start, ly_end)

    out: List[Dict[str, Any]] = []
    for i in range(29, -1, -1):
        d = yest - timedelta(days=i)
        ds = d.strftime("%Y-%m-%d")
        ld = _minus_one_year(d).strftime("%Y-%m-%d")
        out.append({
            "date": ds,
            "sales": cur_map.get(ds, 0),
            "last_year_sales": ly_map.get(ld, 0),
        })
    return out


def _charts_category_bar(conn, sid_filter, start, end) -> List[Dict[str, Any]]:
    """各品类销售额(USD)+ 组感知 health(L1c)。对齐 mwkj2 /sales-by-category。

    store-scope 下同一品类可能混精铺 + 铺货店,故每个品类按「品类内多数行所属组」判一档
    (平票偏保守取铺货),前端据 health 上色,避免「柱绿行红」自相矛盾。
    取销售额 Top10。
    """
    mapping_dict = _fetch_category_mapping(conn)
    p: Dict[str, Any] = {"start": start, "end": end}
    scope = _sid_in_clause(sid_filter, p, col="sa.sid", prefix="s")
    
    rows = conn.execute(text(f"""
        SELECT
            sa.seller_category AS raw_cat,
            COALESCE(NULLIF(s.Marketing_Team, ''), '') AS team,
            COALESCE(SUM(sa.Revenue * COALESCE(er.rate_to_usd, 1)), 0) AS value
        FROM sale_all sa
        LEFT JOIN amz_shop_list s ON sa.sid = s.sid
        LEFT JOIN monthly_exchange_rate er
            ON er.currency_code = COALESCE(sa.currency, 'USD')
           AND er.year = YEAR(sa.order_time) AND er.month = MONTH(sa.order_time)
        WHERE sa.order_time >= :start AND sa.order_time <= :end
          {scope}
        GROUP BY sa.seller_category, team
    """), p).mappings().all()

    
    cat_acc: Dict[str, Dict[str, float]] = {}
    for r in rows:
        cat = _normalize_category(r["raw_cat"], mapping_dict)
        v = _to_float(r["value"])
        acc = cat_acc.setdefault(cat, {"value": 0.0, "jp": 0.0, "ph": 0.0})
        acc["value"] += v
        if is_jp_team(r["team"]):
            acc["jp"] += v
        else:
            acc["ph"] += v

    out: List[Dict[str, Any]] = []
    for name, acc in cat_acc.items():
        
        health = "jp" if acc["jp"] > acc["ph"] else "ph"
        out.append({
            "name": name,
            "value": round(acc["value"], 2),
            "health": health,  
        })
    out.sort(key=lambda x: x["value"], reverse=True)
    return out[:10]
