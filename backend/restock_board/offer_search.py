"""Read-only exact current Listing supplements; never a replenishment recommendation."""
from fastapi import HTTPException
from sqlalchemy import bindparam, text

MAX_TERMS = 50
MAX_TERM_LENGTH = 120
MAX_ROWS = 500


def fetch_offer_search_candidates(conn, *, sid_filter, allowed_operator_names,
                                 shop="all", operator="all", team="all", grade="all", search=None):
    terms = list(dict.fromkeys(term.strip() for term in str(search or "").splitlines() if term.strip()))
    if not terms or sid_filter == [] or allowed_operator_names == [] or grade not in (None, "", "all"):
        return []
    if len(terms) > MAX_TERMS or any(len(term) > MAX_TERM_LENGTH for term in terms):
        raise HTTPException(422, "精确搜索最多50个关键词，每个不超过120个字符")
    clauses = ["l.is_delete='0'", "COALESCE(s.Store_status,'') != '授权异常'",
               "TRIM(COALESCE(l.asin,''))<>''", "TRIM(COALESCE(l.seller_sku,''))<>''",
               "TRIM(COALESCE(l.local_sku,''))<>''", "TRIM(COALESCE(s.Merchandising,''))<>''",
               "(l.local_sku IN :terms OR l.asin IN :terms OR l.seller_sku IN :terms)"]
    params = {"terms": terms, "limit": MAX_ROWS + 1}
    expanding = ["terms"]
    for field, values, key in (("l.sid", sid_filter, "sids"),
                              ("s.Merchandising", allowed_operator_names, "owners")):
        if values is not None:
            clauses.append(f"{field} IN :{key}")
            params[key] = [str(value) for value in values]
            expanding.append(key)
    for field, value, key in (("s.Shop_Name", shop, "shop"),
                              ("s.Merchandising", operator, "operator"),
                              ("s.Marketing_Team", team, "team")):
        if value and value != "all":
            clauses.append(f"{field}=:{key}")
            params[key] = value
    query = text(f"""SELECT /*+ MAX_EXECUTION_TIME(3000) */ DISTINCT
        l.sid,l.asin,l.seller_sku,l.local_sku,l.local_name,l.small_image_url,l.status,l.synced_at,
        s.Shop_Name,s.Merchandising
        FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
        WHERE {' AND '.join(clauses)}
        ORDER BY l.sid,l.asin,l.seller_sku LIMIT :limit""").bindparams(
        *(bindparam(key, expanding=True) for key in expanding))
    rows = conn.execute(query, params).mappings().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(503, "精确搜索匹配链接过多，请缩小店铺、运营或SKU范围后重试")
    found = {}
    for raw in rows:
        sid = str(raw["sid"] or "").strip()
        if not sid.isdigit() or int(sid) <= 0:
            raise HTTPException(503, "精确搜索的当前店铺身份不完整，请核对商品资料")
        key = (sid, str(raw["asin"]).strip().casefold(), str(raw["seller_sku"]).strip().casefold())
        status = str(raw["status"]) if raw["status"] is not None else None
        previous = found.get(key)
        if previous:
            if (previous["localSku"].casefold(), previous["listingStatus"]) != (str(raw["local_sku"]).strip().casefold(), status):
                raise HTTPException(503, "精确搜索的当前Listing身份或状态不唯一，请核对商品资料")
            continue
        found[key] = dict(kind="listing", source="listing_search", id=0, restockId=0, gradeSnapshotId=0,
            canSave=False, blockingReason="recommendation_missing", missingIdentityFields=[],
            sid=sid, shop=raw["Shop_Name"], operator=raw["Merchandising"],
            asin=raw["asin"], sellerSku=raw["seller_sku"], sku=raw["seller_sku"], localSku=raw["local_sku"],
            name=raw["local_name"] or raw["local_sku"], imageUrl=raw["small_image_url"] or "",
            listingStatus=status, listingStatusLabel={"0":"停售","1":"在售"}.get(status,"状态待核"),
            listingSyncedAt=str(raw["synced_at"]) if raw["synced_at"] else None,
            grade=None, gradeSource="unknown", snapshotDate=None, generatedAt=None,
            executionAdvice=None, executionAdviceStatus="not_generated",
            executionAdviceNote="当前Listing没有可用的备货建议快照；未生成采购或发货建议",
            inputSuggestTotal=None, inputSuggestAir=None, inputSuggestKahang=None, inputSuggestSea=None,
            fba=None, reserved=None, stockDays=None, local=None, buying=None,
            rate=None, s7=None, s14=None, s30=None, s90=None, profitCny=None, monthProfit=None)
    return list(found.values())
