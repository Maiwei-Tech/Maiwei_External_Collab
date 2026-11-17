"""Read-only active 精铺 offers, independent of restock/grade snapshots."""
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, text
from mwkj2_api.reporting_groups import reporting_filter

JP_GROUPS = ("演示人员005", "演示人员046", "演示人员015")
MAX_SEARCH_TERMS = 50


def _search_terms(search):
    terms = []
    seen = set()
    for raw_term in str(search or "").splitlines():
        term = raw_term.strip()
        normalized = term.casefold()
        if not term or normalized in seen:
            continue
        seen.add(normalized)
        terms.append(term)
    return terms[:MAX_SEARCH_TERMS]


def listing_quantity(value):
    """Listing quantities are strings; missing/invalid values are not zero sales."""
    try:
        number = Decimal(str(value).strip())
        return int(number) if number.is_finite() and number >= 0 and number == number.to_integral_value() else None
    except InvalidOperation:
        return None


def fetch_jingpu_candidates(conn, *, sid_filter, allowed_operator_names,
                           shop="all", operator="all", team="all", grade="all", search=None,
                           group_europe=False):
    if sid_filter == [] or allowed_operator_names == [] or (
        grade and grade != "all" and "D" not in {g.strip() for g in grade.split(",")}
    ):
        return []
    clauses = ["l.status='1'", "l.is_delete='0'",
               "COALESCE(s.Store_status,'') != '授权异常'",
               reporting_filter('jp', "s.Marketing_Team IN :teams", "l.sid")]
    params = {"teams": JP_GROUPS}
    expanding = ["teams"]
    for field, values, key in (("l.sid", sid_filter, "sids"),
                               ("s.Merchandising", allowed_operator_names, "owners")):
        if values is not None:
            clauses.append(f"{field} IN :{key}")
            params[key] = values
            expanding.append(key)
    for field, value, key in (("s.Shop_Name", shop, "shop"),
                              ("s.Merchandising", operator, "operator"),
                              ("s.Marketing_Team", team, "team")):
        if value and value != "all":
            clauses.append(f"{field}=:{key}")
            params[key] = value
    search_terms = _search_terms(search)
    if search_terms and not group_europe:
        search_groups = []
        for index, term in enumerate(search_terms):
            key = f"q_{index}"
            params[key] = f"%{term}%"
            search_groups.append(
                f"(l.asin LIKE :{key} OR l.seller_sku LIKE :{key} "
                f"OR l.local_sku LIKE :{key} OR l.local_name LIKE :{key})"
            )
        clauses.append("(" + " OR ".join(search_groups) + ")")
    query = text(f"""SELECT DISTINCT l.sid, l.asin, l.seller_sku, l.local_sku,
                        l.local_name, l.small_image_url, s.Shop_Name, s.Merchandising,
                        l.total_volume, l.fourteen_volume, l.thirty_volume, l.synced_at
                    FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
                    WHERE {' AND '.join(clauses)}
                    ORDER BY l.sid, l.asin, l.seller_sku""").bindparams(
        *(bindparam(key, expanding=True) for key in expanding))
    rows = [dict(kind="listing", source="jingpu_listing", id=0, restockId=0,
                 canSave=False, sid=str(r["sid"]), asin=r["asin"],
                 sellerSku=r["seller_sku"], sku=r["seller_sku"],
                 localSku=r["local_sku"], name=r["local_name"],
                 imageUrl=r["small_image_url"], shop=r["Shop_Name"],
                 operator=r["Merchandising"], grade="D", gradeSource="temporary_default",
                 inputSuggestTotal=None, inputSuggestAir=None,
                 inputSuggestKahang=None, inputSuggestSea=None,
                 fba=None, reserved=None, stockDays=None,
                 rate=(listing_quantity(r['thirty_volume']) / 30
                       if listing_quantity(r['thirty_volume']) is not None else None),
                 rateSource='Listing近30天销量÷30', rateWindow='近30日均',
                 listingSyncedAt=str(r['synced_at'] or ''), marginSource='order_profit_sync',
                 s7=listing_quantity(r["total_volume"]),
                 s14=listing_quantity(r["fourteen_volume"]),
                 s30=listing_quantity(r["thirty_volume"]), s90=None,
                 salesSource="listing",
                 local=None, buying=None, profitCny=None, monthProfit=None)
            for r in conn.execute(query, params).mappings()]
    if group_europe:
        from .jingpu_pan_eu import collapse_jingpu_europe
        return collapse_jingpu_europe(conn, rows, search_terms=search_terms)
    return rows
