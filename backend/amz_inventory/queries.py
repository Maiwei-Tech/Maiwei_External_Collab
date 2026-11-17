"""See the collaboration README for environment and data scope."""
from typing import List, Dict, Any, Optional
from sqlalchemy import text


from restock_board.queries import translate_portal_names_to_sids  # noqa: F401  (re-export 供 router import)







_JP_GROUPS = ("演示人员005", "演示人员046", "演示人员015")
_THRESHOLD_JP = (45, 120)   
_THRESHOLD_PH = (15, 90)    


def _thresholds_for_team(marketing_team: Optional[str]) -> tuple:
    """See the collaboration README for environment and data scope."""
    team = (marketing_team or "").strip()
    if team in _JP_GROUPS:
        return _THRESHOLD_JP
    return _THRESHOLD_PH


def _classify_health(available_days: float, thr_min: int, thr_max: int) -> str:
    """short = days < min;healthy = min <= days <= max;overstock = days > max。

    inv>0 且 sales=0 的 999 哨兵天数自然落入 overstock。
    """
    if available_days < thr_min:
        return "short"
    if available_days <= thr_max:
        return "healthy"
    return "overstock"




def _to_float(v: Any) -> float:
    """varchar → float,空串 / None / 不可解析 → 0.0"""
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _to_int(v: Any) -> int:
    return int(_to_float(v))




def _sid_in_clause(
    sid_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str = "sid",
    prefix: str = "s",
) -> str:
    """返回形如 ' AND f.sid IN (:s0,:s1)' 的片段并写入 params。

    sid_filter is None → 返回 ''(admin 不限制)。
    sid_filter == []   → 调用方应已短路;这里防御性返回一个永假条件。
    """
    if sid_filter is None:
        return ""
    if not sid_filter:
        return " AND 1=0"
    placeholders = ",".join([f":{prefix}{i}" for i in range(len(sid_filter))])
    for i, v in enumerate(sid_filter):
        params[f"{prefix}{i}"] = str(v)
    return f" AND {col} IN ({placeholders})"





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


def _normalize_category(
    raw: Optional[str],
    product_name: Optional[str],
    mapping_dict: Dict[str, str],
) -> str:
    """seller_category 原始值 → 统一中文类目。

    照搬 mwkj2 解析链:
      去 [ ] " → 取 JSON 首元素 → ' in ' / ' en ' 取末段 → category_mapping 映射
      → 仍「未分类」时按商品名关键词兜底。
    返回 '未分类' 表示无法归类。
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


def _fetch_category_mapping(conn) -> Dict[str, str]:
    """category_mapping: original_category → unified_chinese(全局映射,与 mwkj2 一致)。"""
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}


def _build_sku_site_map(conn, mapping_dict: Dict[str, str]) -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    sku_site: Dict[str, str] = {}
    
    open_date_as_date = (
        "COALESCE("
        "STR_TO_DATE(SUBSTRING_INDEX(l.open_date_display, ' ', 1), '%Y-%m-%d'),"
        "STR_TO_DATE(SUBSTRING_INDEX(l.open_date, ' ', 1), '%Y-%m-%d'),"
        "STR_TO_DATE(SUBSTRING_INDEX(l.open_date, ' ', 1), '%d/%m/%Y')"
        ")"
    )
    try:
        rows = conn.execute(text(f"""
            SELECT l.local_sku AS local_sku, s.Shop_Name AS shop_name,
                   COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) AS seller_category
            FROM listing l
            LEFT JOIN amz_shop_list s ON l.sid = s.sid
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
              AND (l.seller_category IS NOT NULL AND l.seller_category != ''
                   OR l.seller_category_new IS NOT NULL AND l.seller_category_new != '')
              AND s.Shop_Name IS NOT NULL
              AND (
                    {open_date_as_date} >= DATE_SUB(CURDATE(), INTERVAL 180 DAY)
                    OR {open_date_as_date} IS NULL
                  )
        """)).mappings().all()
    except Exception:
        return sku_site

    for r in rows:
        local_sku = r.get("local_sku")
        shop_name = r.get("shop_name")
        raw_cat = (r.get("seller_category") or "").strip()
        if not local_sku or not shop_name or not raw_cat:
            continue
        
        cat = raw_cat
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
            continue
        site = str(shop_name).split("-")[-1]
        key = f"{local_sku}_{site}"
        if key not in sku_site:
            sku_site[key] = cat
    return sku_site




def fetch_inventory_overview(conn, sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    """KPI 卡数据。sid_filter:None = admin 全部;非空 = WHERE sid IN(...);[] = 调用方应短路。

    返回 dict:total_inventory / inbound_inventory / new_product_count /
              avg_daily_sales / over_age_qty / over_age_rate
    """
    
    p1: Dict[str, Any] = {}
    fba_where = "1=1" + _sid_in_clause(sid_filter, p1, col="f.sid", prefix="a")
    row1 = conn.execute(text(f"""
        SELECT
            SUM(
                CAST(f.FBA_Available AS UNSIGNED) +
                CAST(f.Pending_Transfer AS UNSIGNED) +
                CAST(f.In_Transfer AS UNSIGNED) +
                CAST(f.Pending_Shipment AS UNSIGNED) +
                CAST(f.In_Transit_Standard AS UNSIGNED) +
                CAST(f.In_Stocking AS UNSIGNED)
            ) AS total_inventory,
            SUM(
                CAST(f.Pending_Transfer AS UNSIGNED) +
                CAST(f.In_Transfer AS UNSIGNED) +
                CAST(f.Pending_Shipment AS UNSIGNED) +
                CAST(f.In_Transit_Standard AS UNSIGNED) +
                CAST(f.In_Stocking AS UNSIGNED)
            ) AS total_inbound
        FROM fba f
        WHERE {fba_where}
    """), p1).mappings().first()
    total_inventory = _to_int(row1["total_inventory"]) if row1 else 0
    inbound_inventory = _to_int(row1["total_inbound"]) if row1 else 0

    
    p2: Dict[str, Any] = {}
    nm_where = (
        "n.shelf_date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
        + _sid_in_clause(sid_filter, p2, col="n.sid", prefix="b")
    )
    row2 = conn.execute(text(f"""
        SELECT COUNT(DISTINCT n.asin) AS new_count
        FROM new_arrival_monitoring_history n
        WHERE {nm_where}
    """), p2).mappings().first()
    new_product_count = int(row2["new_count"]) if row2 and row2["new_count"] else 0

    
    p3: Dict[str, Any] = {}
    np_where = (
        "n.shelf_date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
        + _sid_in_clause(sid_filter, p3, col="n.sid", prefix="c")
    )
    np_rows = conn.execute(text(f"""
        SELECT DISTINCT n.sid AS sid, n.asin AS asin
        FROM new_arrival_monitoring_history n
        WHERE {np_where}
          AND n.asin IS NOT NULL AND n.asin != ''
    """), p3).mappings().all()

    avg_daily_sales = 0.0
    if np_rows:
        asin_list = list({r["asin"] for r in np_rows})
        sid_list = list({str(r["sid"]) for r in np_rows})
        
        sp: Dict[str, Any] = {}
        asin_ph = ",".join([f":sa{i}" for i in range(len(asin_list))])
        for i, v in enumerate(asin_list):
            sp[f"sa{i}"] = v
        sid_ph = ",".join([f":ss{i}" for i in range(len(sid_list))])
        for i, v in enumerate(sid_list):
            sp[f"ss{i}"] = v
        srow = conn.execute(text(f"""
            SELECT SUM(Sales) AS total_sales
            FROM sale_all
            WHERE order_time >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
              AND order_time < CURDATE()
              AND ASIN IN ({asin_ph})
              AND sid IN ({sid_ph})
        """), sp).mappings().first()
        total_sales_7d = _to_int(srow["total_sales"]) if srow else 0
        avg_daily_sales = round(total_sales_7d / 7.0, 1)

    
    
    p4: Dict[str, Any] = {}
    age_where = (
        "sl.Store_status LIKE '%正常%'"
        + _sid_in_clause(sid_filter, p4, col="fba.sid", prefix="d")
    )
    row4 = conn.execute(text(f"""
        SELECT
          SUM(
            CAST(fba.FBA_Available AS UNSIGNED) + CAST(fba.Pending_Transfer AS UNSIGNED) +
            CAST(fba.In_Transfer AS UNSIGNED) + CAST(fba.Pending_Shipment AS UNSIGNED) +
            CAST(fba.In_Transit_Standard AS UNSIGNED) + CAST(fba.In_Stocking AS UNSIGNED)
          ) AS total,
          SUM(
            COALESCE(fba.Inventory_Age_181_270_Days, 0) + COALESCE(fba.Inventory_Age_271_330_Days, 0) +
            COALESCE(fba.Inventory_Age_331_365_Days, 0) + COALESCE(fba.Inventory_Age_Over_365_Days, 0)
          ) AS over_age
        FROM fba fba
        INNER JOIN amz_shop_list sl ON fba.sid = sl.sid
        WHERE {age_where}
    """), p4).mappings().first()
    age_total = _to_int(row4["total"]) if row4 else 0
    over_age_qty = _to_int(row4["over_age"]) if row4 else 0
    
    over_age_rate = round(over_age_qty / age_total * 100, 2) if age_total > 0 else 0.0

    return {
        "total_inventory": total_inventory,
        "inbound_inventory": inbound_inventory,
        "new_product_count": new_product_count,
        "avg_daily_sales": avg_daily_sales,
        "over_age_qty": over_age_qty,
        "over_age_rate": over_age_rate,
    }




def fetch_inventory_health_rows(
    conn,
    scope: str,
    sid_filter: Optional[List[str]],
    keyword: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    mapping_dict = _fetch_category_mapping(conn)
    sku_site_map = _build_sku_site_map(conn, mapping_dict)
    if scope == "new":
        raw_rows = _fetch_new_scope_rows(conn, sid_filter, keyword)
    else:
        raw_rows = _fetch_all_scope_rows(conn, sid_filter, keyword)

    out: List[Dict[str, Any]] = []
    for r in raw_rows:
        inventory = _to_int(r.get("inventory"))
        if inventory <= 5:
            continue
        sales_7d = _to_int(r.get("sales_7d"))
        original_category = (r.get("seller_category") or "").strip()
        product_name = r.get("product_name") or ""
        shop_name = r.get("shop_name") or ""
        local_sku = r.get("local_sku") or ""
        category = _normalize_category(original_category, product_name, mapping_dict)

        
        if category == "未分类" and local_sku and shop_name:
            site = str(shop_name).split("-")[-1]
            sku_cat = sku_site_map.get(f"{local_sku}_{site}")
            if sku_cat:
                category = sku_cat

        avg_daily = sales_7d / 7.0
        if avg_daily > 0:
            available_days = round(inventory / avg_daily, 1)
        elif inventory == 0:
            available_days = 0.0
        else:
            available_days = 999.0  

        
        thr_min, thr_max = _thresholds_for_team(r.get("marketing_team"))
        health = _classify_health(available_days, thr_min, thr_max)

        out.append({
            "sid": str(r.get("sid")) if r.get("sid") is not None else "",
            "shop_name": shop_name,
            "asin": r.get("asin") or "",
            "sku": local_sku,
            "product_name": product_name,
            "category": category,
            "original_category": original_category,
            "inventory": inventory,
            "sales_7d": sales_7d,
            "avg_daily_sales": round(avg_daily, 2),
            "available_days": available_days,
            "health": health,
            
            
            "marketing_team": (r.get("marketing_team") or "").strip(),
        })
    return out


def _kw_clause(keyword: Optional[str], params: Dict[str, Any], cols: List[str]) -> str:
    """模糊关键词:对给定列做 LIKE OR。"""
    if not keyword:
        return ""
    params["kw"] = f"%{keyword}%"
    ors = " OR ".join([f"{c} LIKE :kw" for c in cols])
    return f" AND ({ors})"


def _fetch_new_scope_rows(
    conn, sid_filter: Optional[List[str]], keyword: Optional[str]
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    params: Dict[str, Any] = {}
    
    sid_clause_cand = _sid_in_clause(sid_filter, params, col="sid", prefix="n")
    
    l_params: Dict[str, Any] = {}
    sid_clause_listing = _sid_in_clause(sid_filter, l_params, col="l.sid", prefix="l")
    params.update(l_params)

    kw_clause = _kw_clause(
        keyword, params,
        ["l.asin", "l.local_sku", "l.seller_sku", "l.local_name", "l.item_name"],
    )

    
    sql = f"""
        SELECT
          l.sid AS sid, l.asin AS asin, l.local_sku AS local_sku,
          s.Shop_Name AS shop_name,
          s.Marketing_Team AS marketing_team,
          COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) AS seller_category,
          COALESCE(l.local_name, l.item_name, '') AS product_name,
          (CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
           CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
           CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) AS inventory
        FROM (
            SELECT DISTINCT sid, asin
            FROM new_arrival_monitoring_history
            WHERE DATE(shelf_date) >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
              AND DATE(shelf_date) <= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
              AND asin IS NOT NULL AND asin != ''
              {sid_clause_cand}
        ) cand
        INNER JOIN listing l ON l.sid = cand.sid AND l.asin = cand.asin
        LEFT JOIN amz_shop_list s ON l.sid = s.sid
        LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
        WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
          {sid_clause_listing}
          {kw_clause}
    """
    rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
    if not rows:
        return []
    _attach_sales_7d(conn, rows)
    return rows


def _fetch_all_scope_rows(
    conn, sid_filter: Optional[List[str]], keyword: Optional[str]
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    params: Dict[str, Any] = {}
    sid_clause = _sid_in_clause(sid_filter, params, col="l.sid", prefix="l")
    kw_clause = _kw_clause(
        keyword, params,
        ["l.asin", "l.local_sku", "l.seller_sku", "l.local_name", "l.item_name"],
    )

    sql = f"""
        SELECT
          l.sid AS sid, l.asin AS asin, l.local_sku AS local_sku,
          s.Shop_Name AS shop_name,
          s.Marketing_Team AS marketing_team,
          COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) AS seller_category,
          COALESCE(l.local_name, l.item_name, '') AS product_name,
          (CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
           CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
           CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) AS inventory
        FROM listing l
        LEFT JOIN amz_shop_list s ON l.sid = s.sid
        LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
        WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
          AND s.Store_status LIKE '%正常%'
          {sid_clause}
          {kw_clause}
    """
    rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
    if not rows:
        return []
    _attach_sales_7d(conn, rows)
    return rows


def _attach_sales_7d(conn, rows: List[Dict[str, Any]]) -> None:
    """See the collaboration README for environment and data scope."""
    pairs = list({(str(r["sid"]), r["asin"]) for r in rows if r.get("sid") and r.get("asin")})
    sales_map: Dict[str, int] = {}
    BATCH = 500
    for i in range(0, len(pairs), BATCH):
        batch = pairs[i:i + BATCH]
        sp: Dict[str, Any] = {}
        conds = []
        for j, (sid_v, asin_v) in enumerate(batch):
            sp[f"bs{j}"] = sid_v
            sp[f"ba{j}"] = asin_v
            conds.append(f"(sa.sid = :bs{j} AND sa.ASIN = :ba{j})")
        cond_sql = " OR ".join(conds)
        brows = conn.execute(text(f"""
            SELECT sa.sid AS sid, sa.ASIN AS asin, SUM(sa.Sales) AS total_sales
            FROM sale_all sa
            WHERE sa.order_time >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
              AND sa.order_time < CURDATE()
              AND ({cond_sql})
            GROUP BY sa.sid, sa.ASIN
        """), sp).mappings().all()
        for br in brows:
            sales_map[f"{br['sid']}_{br['asin']}"] = _to_int(br["total_sales"])

    for r in rows:
        r["sales_7d"] = sales_map.get(f"{r['sid']}_{r['asin']}", 0)
