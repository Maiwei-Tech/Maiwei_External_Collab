"""Read-only current FBA overview. Physical pools are counted once, not per offer."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, text


FIELDS = {
    "sellable": "afn_fulfillable_quantity", "reserved": "afn_reserved_quantity",
    "shipped": "afn_inbound_shipped_quantity", "receiving": "afn_inbound_receiving_quantity",
}
RESERVED = ("reserved_fc_transfers", "reserved_fc_processing", "reserved_customerorders")
AGE = ("inv_age_0_to_90_days", "inv_age_91_to_180_days", "inv_age_181_to_270_days",
       "inv_age_271_to_330_days", "inv_age_331_to_365_days", "inv_age_365_plus_days")
METRICS = (*FIELDS, "aged", "transfers", "processing", "customerOrders")
EU_COUNTRIES = {"德国", "法国", "西班牙", "意大利", "荷兰", "瑞典", "波兰", "比利时", "爱尔兰"}


def quantity(value):
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number >= 0 and number == number.to_integral_value() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def members(row):
    return frozenset(x.strip() for x in str(row.get("seller_group_name") or "").split(",") if x.strip())


def stock_key(row):
    return tuple(str(row.get(key) or "").strip() for key in
                 ("name", "seller_group_name", "asin", "seller_sku", "fnsku"))


def total(values):
    values = list(values)
    return sum(values) if values and all(v is not None for v in values) else None


def build_overview(shops, stocks, sales, now):
    """Merge connected shared shops, so stock and shop sales retain the same scope."""
    names = {s["Shop_Name"] for s in shops}
    parent = {name: name for name in names}

    def root(name):
        while parent[name] != name:
            name = parent[name]
        return name

    for row in stocks:
        selected = sorted(members(row) & names)
        for name in selected[1:]:
            parent[root(name)] = root(selected[0])
    
    
    
    observed = set().union(*(members(r) for r in stocks)) if stocks else set()
    missing_accounts = {}
    for shop in shops:
        account = str(shop.get("Store_Account_id") or "").strip()
        if account and account != '0' and shop.get("Country_name_where_the_mall_is_located") in EU_COUNTRIES \
                and shop["Shop_Name"] not in observed:
            missing_accounts.setdefault(account, []).append(shop["Shop_Name"])
    grouped_missing = set()
    for selected in missing_accounts.values():
        if len(selected) < 2:
            continue
        grouped_missing.update(selected)
        for name in selected[1:]:
            parent[root(name)] = root(selected[0])
    groups = {}
    for shop in shops:
        groups.setdefault(root(shop["Shop_Name"]), []).append(shop)
    duplicate_keys = Counter(stock_key(row) for row in stocks)
    sales_by_sid = {str(row["sid"]): row for row in sales}
    results = []
    for grouped in groups.values():
        own = {s["Shop_Name"] for s in grouped}
        rows = [row for row in stocks if members(row) & own]
        partial = any(not members(row).issubset(names) for row in rows)
        shared = any(len(members(row)) > 1 for row in rows)
        issues = []
        timestamps = [row.get("sync_time") for row in rows]
        source_ok = bool(rows) and all(isinstance(t, datetime) and
            now - timedelta(hours=48) <= t <= now + timedelta(minutes=5) for t in timestamps)
        
        
        identities_ok = all((all(stock_key(r)) and duplicate_keys[stock_key(r)] == 1)
            or (not r.get("fnsku") and all(quantity(r.get(f)) == 0 for f in (*FIELDS.values(), *RESERVED, *AGE)))
            for r in rows)
        matched = set().union(*(members(r) for r in rows)) if rows else set()
        complete = own.issubset(matched)
        if not complete:
            issues.append("部分店铺未匹配到库存，未按零库存处理")
        if not source_ok:
            issues.append("库存时间缺失、超过48小时或异常")
        if not identities_ok:
            issues.append("库存物理行身份缺失或重复")
        if partial:
            issues.append("仅选择共享池部分店铺，库存为共享池总量，覆盖天数待核验")
        pool_basis = 'account_eu_missing' if len(own) > 1 and own.issubset(grouped_missing) else None
        if pool_basis:
            issues.append("同账号欧盟站点合并展示，尚未取得库存池明细；不借用英国仓库存")
        item = dict(shops=sorted(own), operators=sorted({str(s.get("Merchandising") or "未分配") for s in grouped}),
                    shared=shared, partialPool=partial, poolBasis=pool_basis, issues=issues)
        for key, field in FIELDS.items():
            item[key] = total(quantity(r.get(field)) for r in rows) if complete and identities_ok else None
        for key, field in zip(("transfers", "processing", "customerOrders"), RESERVED):
            item[key] = total(quantity(r.get(field)) for r in rows) if complete and identities_ok else None
        item["aged"] = total(total(quantity(r.get(f)) for f in AGE[2:]) for r in rows) if complete and identities_ok else None
        age_ok = all(quantity(r.get("afn_fulfillable_quantity")) is not None and
            total(quantity(r.get(f)) for f in AGE) == quantity(r.get("afn_fulfillable_quantity")) for r in rows)
        item["ageVerified"] = bool(source_ok and age_ok and complete and identities_ok)
        item["agedRate"] = (item["aged"] / item["sellable"] * 100
            if source_ok and age_ok and item["aged"] is not None and item["sellable"] else None)
        scoped_sales = [sales_by_sid.get(str(s["sid"])) for s in grouped]
        item["sales7d"] = total(quantity(r.get("sales7d")) if r else None for r in scoped_sales)
        item["yesterday"] = total(quantity(r.get("yesterday")) if r else None for r in scoped_sales)
        item["avgDaily"] = item["sales7d"] / 7 if item["sales7d"] is not None else None
        item["coverDays"] = (item["sellable"] * 7 / item["sales7d"]
            if source_ok and not partial and item["sellable"] is not None and item["sales7d"] else None)
        valid_times = [t for t in timestamps if isinstance(t, datetime)]
        item["sourceMin"] = min(valid_times).isoformat(sep=" ") if valid_times else None
        item["sourceMax"] = max(valid_times).isoformat(sep=" ") if valid_times else None
        item["fresh"] = source_ok
        results.append(item)
    results.sort(key=lambda r: (r["aged"] is None, -(r["aged"] or 0), r["shops"]))
    summary = {key: total(row[key] for row in results) for key in (*METRICS, "sales7d", "yesterday")}
    summary["metricScopes"] = {}
    for key in METRICS:
        valid = [r for r in results if r["fresh"] and not r["partialPool"] and r[key] is not None]
        summary[key] = total(r[key] for r in valid)
        summary["metricScopes"][key] = {
            "includedShops": sum(len(r["shops"]) for r in valid),
            "excludedShops": sorted(name for r in results
                if not r["fresh"] or r["partialPool"] or r[key] is None for name in r["shops"]),
        }
    summary["avgDaily"] = summary["sales7d"] / 7 if summary["sales7d"] is not None else None
    comparable = [r for r in results if r["coverDays"] is not None]
    summary["coverSellable"] = total(r["sellable"] for r in comparable)
    summary["coverSales7d"] = total(r["sales7d"] for r in comparable)
    summary["coverAvgDaily"] = summary["coverSales7d"] / 7 if comparable else None
    summary["coverDays"] = (summary["coverSellable"] * 7 / summary["coverSales7d"] if comparable else None)
    summary["coverIncludedShops"] = sum(len(r["shops"]) for r in comparable)
    summary["coverExcludedShops"] = sorted(name for r in results if r["coverDays"] is None for name in r["shops"])
    summary["agedRate"] = (summary["aged"] / summary["sellable"] * 100
        if results and all(r["ageVerified"] for r in results) and summary["sellable"] else None)
    summary["shared"] = any(r["shared"] for r in results)
    start, end = now.date() - timedelta(days=7), now.date() - timedelta(days=1)
    return dict(rows=results, summary=summary, salesStart=start.isoformat(), salesEnd=end.isoformat(),
                source="fba_v2 / sale_all", sourceMin=min((r["sourceMin"] for r in results if r["sourceMin"]), default=None),
                sourceMax=max((r["sourceMax"] for r in results if r["sourceMax"]), default=None))


def load_overview(conn, person, sid_filter, group_type, now):
    from mwkj2_api.reporting_groups import reporting_team_condition
    from mwkj2_api.inventory_router import _sid_in_clause, JP_GROUPS, PH_REPORTING_GROUPS
    params = {"person": person}
    scope = _sid_in_clause(sid_filter, params, "sid", "scope")
    teams = JP_GROUPS if group_type == "jp" else PH_REPORTING_GROUPS if group_type == "ph" else None
    if teams:
        scope += ' AND ' + reporting_team_condition(group_type, 'Marketing_Team', 'sid', params, 'team', teams)
    shops = conn.execute(text(f"""
        SELECT id, sid, Shop_Name, Merchandising, Store_Account_id,
               Country_name_where_the_mall_is_located FROM amz_shop_list
        WHERE TRIM(person_in_charge)=:person AND sid IS NOT NULL
          AND COALESCE(TRIM(Store_status), '') NOT IN ('停用','已停用','关停','授权异常') {scope}
        ORDER BY id DESC
    """), params).mappings().all()
    
    unique, seen_sids = {}, set()
    for s in shops:
        if s["Shop_Name"] not in unique and str(s["sid"]) not in seen_sids:
            unique[s["Shop_Name"]] = dict(s)
            seen_sids.add(str(s["sid"]))
    shops = list(unique.values())
    if not shops:
        return build_overview([], [], [], now)
    columns = list(dict.fromkeys([*FIELDS.values(), *RESERVED, *AGE]))
    query = text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ name, seller_group_name, asin, seller_sku, fnsku,
               sync_time, {', '.join(columns)} FROM fba_v2 f
        WHERE EXISTS (SELECT 1 FROM amz_shop_list s WHERE s.sid IN :sids
          AND s.Shop_Name IN :shops
          AND FIND_IN_SET(REPLACE(TRIM(s.Shop_Name), ' ', ''), REPLACE(f.seller_group_name, ' ', '')) > 0)
        LIMIT 30001
    """).bindparams(bindparam("sids", expanding=True), bindparam("shops", expanding=True))
    stocks = [dict(r) for r in conn.execute(query, {"sids": [s["sid"] for s in shops], "shops": list(unique)}).mappings()]
    if len(stocks) > 30000:
        from fastapi import HTTPException
        raise HTTPException(422, "库存范围过大，请减少所选店铺")
    query = text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, SUM(Sales) AS sales7d,
            SUM(CASE WHEN order_time >= :yesterday THEN Sales ELSE 0 END) AS yesterday
        FROM sale_all WHERE sid IN :sids AND order_time >= :start AND order_time < :end GROUP BY sid
    """).bindparams(bindparam("sids", expanding=True))
    midnight = datetime.combine(now.date(), datetime.min.time())
    sales = [dict(r) for r in conn.execute(query, dict(sids=[str(s["sid"]) for s in shops],
        start=(midnight-timedelta(days=7)).date(), yesterday=(midnight-timedelta(days=1)).date(), end=midnight.date())).mappings()]
    return build_overview(shops, stocks, sales, now)
