"""铺货 BI 看板的所有业务库 SQL,集中管理。

业务库的复杂之处:
- `fba_v2` 的 Pan-EU 行可用 sid=0；必须按原生 seller_group_name 归属库存池
- `sku_details` 发货计划没有稳定 offer 身份，只能按店铺 + 本地 SKU 作为共享证据
- FBA 按 seller group + ASIN + Seller SKU；sale_all / sp_report 按 sid + ASIN + Seller SKU
- `listing.average_seven_volume / total_volume` 等销量字段是 varchar

当前合同见 `docs/modules/restock_board.md`。
"""
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy import text
from restock_board.sp_storage import sp_config_table

from restock_board.shipping_status import classify_shipping_progress


OfferKey = Tuple[str, str, str]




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


def normalize_offer_key(sid: Any, asin: Any, seller_sku: Any) -> OfferKey:
    """Normalize only comparison keys; response values keep their source casing."""
    return (
        str(sid or "").strip(),
        str(asin or "").strip().upper(),
        str(seller_sku or "").strip().casefold(),
    )


def _normalize_sku_key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _unique_offer_keys(offers: List[OfferKey]) -> List[OfferKey]:
    return list(dict.fromkeys(
        normalize_offer_key(sid, asin, seller_sku)
        for sid, asin, seller_sku in offers
        if sid is not None and asin and seller_sku
    ))




def fetch_listings_with_inventory(
    conn,
    sid_filter: Optional[List[str]] = None,
    keyword: Optional[str] = None,
    limit: int = 1000,
    exact_asin: Optional[str] = None,
    exact_seller_sku: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """主聚合查询:每行一个 (sid, asin, seller_sku) offer。

    FBA、销量和广告必须继续使用这三个字段，不能把同店同 ASIN 的另一 Seller SKU
    数据合并进来。local_qty 的来源粒度单独在响应/文档中声明。

    sid_filter:None = admin 看全部;[] = 无可见 → 调用方应短路;非空 = WHERE sid IN
    """
    where_clauses = ["l.status = '1'", "l.is_delete = '0'"]
    params: Dict[str, Any] = {}

    if sid_filter is not None:
        if not sid_filter:
            return []
        placeholders = ",".join([f":s{i}" for i in range(len(sid_filter))])
        where_clauses.append(f"l.sid IN ({placeholders})")
        for i, v in enumerate(sid_filter):
            params[f"s{i}"] = str(v)

    if keyword:
        where_clauses.append(
            "(l.seller_sku LIKE :kw OR l.asin LIKE :kw OR l.local_sku LIKE :kw OR l.item_name LIKE :kw)"
        )
        params["kw"] = f"%{keyword}%"

    if exact_asin is not None:
        where_clauses.append("UPPER(TRIM(l.asin)) = :exact_asin")
        params["exact_asin"] = str(exact_asin).strip().upper()

    if exact_seller_sku is not None:
        where_clauses.append(
            "LOWER(TRIM(l.seller_sku)) = :exact_seller_sku"
        )
        params["exact_seller_sku"] = str(exact_seller_sku).strip().casefold()

    where_sql = " AND ".join(where_clauses)

    
    listing_sql = f"""
        SELECT
          l.sid, l.asin, l.seller_sku, l.local_sku, l.item_name, l.local_name,
          l.small_image_url, l.open_date, l.marketplace,
          s.Shop_Name AS shop_name,
          l.average_seven_volume, l.average_thirty_volume,
          l.total_volume, l.fourteen_volume, l.thirty_volume, l.yesterday_volume
        FROM listing l
        LEFT JOIN amz_shop_list s ON s.sid = l.sid
        WHERE {where_sql}
          AND l.asin IS NOT NULL AND l.asin != ''
        ORDER BY l.sid, l.asin, l.seller_sku
        LIMIT :lim
    """
    params["lim"] = limit

    rows = conn.execute(text(listing_sql), params).mappings().all()
    if not rows:
        return []

    
    
    offer_keys = _unique_offer_keys([
        (r["sid"], r["asin"], r["seller_sku"])
        for r in rows
    ])

    
    fba_map = _fetch_fba_current(conn, offer_keys)

    
    local_map = _fetch_local_qty(conn, offer_keys)
    
    sku_to_asin: Dict[str, str] = {}
    for r in rows:
        for k in (r["local_sku"], r["seller_sku"]):
            if k:
                sku_to_asin[k] = r["asin"]
    purchase_map = _fetch_purchase_pending_by_sku(conn, list(sku_to_asin.keys()))

    
    out: List[Dict[str, Any]] = []
    for r in rows:
        asin = r["asin"]
        seller_sku = str(r["seller_sku"] or "")
        normalized_offer_key = normalize_offer_key(r["sid"], asin, seller_sku)
        has_fba_snapshot = normalized_offer_key in fba_map
        fba = fba_map.get(normalized_offer_key, {})
        local_key = normalized_offer_key[1:]
        if has_fba_snapshot:
            breakdown = {
                "sellable": _to_int(fba.get("FBA_Sellable")),
                "reserved": _to_int(fba.get("FBA_Reserved")),
                "reserved_fc_transfers": _to_int(fba.get("Reserved_FC_Transfers")),
                "reserved_fc_processing": _to_int(fba.get("Reserved_FC_Processing")),
                "reserved_customer_orders": _to_int(fba.get("Reserved_Customer_Orders")),
                "inbound_working": _to_int(fba.get("Inbound_Working")),
                "inbound_shipped": _to_int(fba.get("Inbound_Shipped")),
                "inbound_receiving": _to_int(fba.get("Inbound_Receiving")),
                "total_fulfillable": _to_int(fba.get("Total_Fulfillable")),
                "unsellable": _to_int(fba.get("Unsellable")),
                "researching": _to_int(fba.get("Researching")),
            }
            
            
            breakdown.update({
                "available": breakdown["sellable"],
                "pending_transfer": breakdown["reserved_fc_transfers"],
                "in_transfer": breakdown["reserved_fc_processing"],
                "pending_shipment": breakdown["reserved_customer_orders"],
                "in_transit_standard": breakdown["inbound_shipped"],
                "in_transit_actual": None,
                "in_stocking": breakdown["inbound_receiving"],
                "planned_stock_in": breakdown["inbound_working"],
            })
            
            
            fba_current = breakdown["sellable"] + breakdown["reserved"]
            fba_inbound = breakdown["inbound_shipped"] + breakdown["inbound_receiving"]
            fba_planned = breakdown["inbound_working"]
        else:
            
            
            breakdown = {
                "sellable": None,
                "reserved": None,
                "reserved_fc_transfers": None,
                "reserved_fc_processing": None,
                "reserved_customer_orders": None,
                "inbound_working": None,
                "inbound_shipped": None,
                "inbound_receiving": None,
                "total_fulfillable": None,
                "unsellable": None,
                "researching": None,
            }
            breakdown.update({
                "available": None,
                "pending_transfer": None,
                "in_transfer": None,
                "pending_shipment": None,
                "in_transit_standard": None,
                "in_transit_actual": None,
                "in_stocking": None,
                "planned_stock_in": None,
            })
            fba_current = None
            fba_inbound = None
            fba_planned = None

        seller_groups = _split_source_values(fba.get("Seller_Groups"))
        inventory_pool_shared = any("," in value for value in seller_groups)
        fba_scope = {
            "kind": "history_offer" if fba.get("History_Fallback") else "seller_group_offer",
            "shop_name": str(r.get("shop_name") or ""),
            "matched_by": "sid+asin+msku" if fba.get("History_Fallback") else "shop_name_in_seller_group+asin+seller_sku",
            "offer_attribution": has_fba_snapshot,
            "store_attribution": has_fba_snapshot and not inventory_pool_shared,
            "inventory_pool_shared": inventory_pool_shared,
            "warehouses": _split_source_values(fba.get("Warehouse_Names")),
            "fnskus": _split_source_values(fba.get("FNSKUs")),
            "sync_time": fba.get("Sync_Time"),
        }

        out.append({
            "sid": r["sid"],
            "asin": asin,
            "shop_name": r.get("shop_name"),
            "seller_sku": r["seller_sku"],
            "local_sku": r["local_sku"],
            "title": r["item_name"],
            "product_name": r.get("local_name"),
            "image_url": _upgrade_image_url(r["small_image_url"]),
            "open_date": r["open_date"],
            "marketplace": r["marketplace"],
            
            "fba_total": fba_current,
            "fba_current": fba_current,
            "fba_inbound": fba_inbound,
            "fba_planned": fba_planned,
            "fba_total_available": has_fba_snapshot,
            "fba_source": ("fba_history_fallback" if fba.get("History_Fallback") else "fba_v2_seller_group") if has_fba_snapshot else "unavailable",
            "fba_breakdown_complete": has_fba_snapshot,
            "fba_breakdown": breakdown,
            "fba_scope": fba_scope,
            
            
            "local_qty": local_map.get(local_key),
            "local_qty_available": local_key in local_map,
            "local_qty_scope": "asin_seller_sku",
            "local_qty_store_attribution": False,
            "purchase_pending": (
                purchase_map.get(_normalize_sku_key(r["local_sku"]), 0)
                + purchase_map.get(_normalize_sku_key(r["seller_sku"]), 0)
                if _normalize_sku_key(r["local_sku"])
                != _normalize_sku_key(r["seller_sku"])
                else purchase_map.get(_normalize_sku_key(r["local_sku"]), 0)
            ),
            
            "_listing_avg_7d": _to_float(r["average_seven_volume"]),
            "_listing_avg_30d": _to_float(r["average_thirty_volume"]),
            "_listing_7d": _to_int(r["total_volume"]),
            "_listing_14d": _to_int(r["fourteen_volume"]),
            "_listing_30d": _to_int(r["thirty_volume"]),
        })

    return out





def _split_source_values(value: Any) -> List[str]:
    return [part for part in str(value or "").split("||") if part]

def _fetch_fba_current(conn, offers: List[OfferKey]) -> Dict[OfferKey, Dict[str, Any]]:
    """按 fba_v2 原生 seller group 归属汇总每个 offer 的全部 FNSKU 行。

    fba_v2 是上游覆盖更新的当前状态表；不能用全表 MAX(sync_time) 过滤，避免在
    增量刷新期间把尚未写到同一时点的合法行隐藏掉。
    """
    offers = _unique_offer_keys(offers)
    if not offers:
        return {}
    offer_ph = ",".join([f"(:s{i}, :a{i}, :m{i})" for i in range(len(offers))])
    params: Dict[str, Any] = {}
    for i, (sid, asin, seller_sku) in enumerate(offers):
        params[f"s{i}"] = sid
        params[f"a{i}"] = asin
        params[f"m{i}"] = seller_sku

    sql = f"""
        SELECT
          l.sid AS Target_SID,
          l.asin AS Target_ASIN,
          l.seller_sku AS Target_Seller_SKU,
          MAX(s.Shop_Name) AS Target_Shop_Name,
          SUM(COALESCE(f.afn_fulfillable_quantity, 0)) AS FBA_Sellable,
          SUM(COALESCE(f.afn_reserved_quantity, 0)) AS FBA_Reserved,
          SUM(COALESCE(f.reserved_fc_transfers, 0)) AS Reserved_FC_Transfers,
          SUM(COALESCE(f.reserved_fc_processing, 0)) AS Reserved_FC_Processing,
          SUM(COALESCE(f.reserved_customerorders, 0)) AS Reserved_Customer_Orders,
          SUM(COALESCE(f.afn_inbound_working_quantity, 0)) AS Inbound_Working,
          SUM(COALESCE(f.afn_inbound_shipped_quantity, 0)) AS Inbound_Shipped,
          SUM(COALESCE(f.afn_inbound_receiving_quantity, 0)) AS Inbound_Receiving,
          SUM(COALESCE(f.total_fulfillable_quantity, 0)) AS Total_Fulfillable,
          SUM(COALESCE(f.afn_unsellable_quantity, 0)) AS Unsellable,
          SUM(COALESCE(f.afn_researching_quantity, 0)) AS Researching,
          GROUP_CONCAT(DISTINCT f.name ORDER BY f.name SEPARATOR '||') AS Warehouse_Names,
          GROUP_CONCAT(DISTINCT f.seller_group_name ORDER BY f.seller_group_name SEPARATOR '||') AS Seller_Groups,
          GROUP_CONCAT(DISTINCT f.fnsku ORDER BY f.fnsku SEPARATOR '||') AS FNSKUs,
          MAX(f.sync_time) AS Sync_Time
        FROM listing l
        INNER JOIN amz_shop_list s ON s.sid = l.sid
        INNER JOIN fba_v2 f
          ON f.asin = l.asin
         AND f.seller_sku = l.seller_sku
         AND FIND_IN_SET(
               REPLACE(TRIM(s.Shop_Name), ' ', ''),
               REPLACE(f.seller_group_name, ' ', '')
             ) > 0
        WHERE (
          TRIM(l.sid),
          UPPER(TRIM(l.asin)),
          LOWER(TRIM(l.seller_sku))
        ) IN ({offer_ph})
        GROUP BY l.sid, l.asin, l.seller_sku
    """
    rows = conn.execute(text(sql), params).mappings().all()
    result = {
        normalize_offer_key(
            r["Target_SID"], r["Target_ASIN"], r["Target_Seller_SKU"]
        ): dict(r)
        for r in rows
    }
    missing = [key for key in offers if key not in result]
    if missing:
        from .fba_history_fallback import fetch_history_fallback
        result.update(fetch_history_fallback(conn, missing))
    return result




def _fetch_local_qty(
    conn,
    offers: List[OfferKey],
) -> Dict[Tuple[str, str], int]:
    asin_seller_keys = list(dict.fromkeys(
        (asin, seller_sku)
        for _, asin, seller_sku in _unique_offer_keys(offers)
    ))
    if not asin_seller_keys:
        return {}
    placeholders = ",".join([
        f"(:a{i}, :m{i})" for i in range(len(asin_seller_keys))
    ])
    params: Dict[str, Any] = {}
    for i, (asin, seller_sku) in enumerate(asin_seller_keys):
        params[f"a{i}"] = asin
        params[f"m{i}"] = seller_sku
    sql = f"""
        SELECT asin, seller_sku, SUM(quantity_on_hand) AS qty
        FROM local_inventory
        WHERE (asin, seller_sku) IN ({placeholders})
        GROUP BY asin, seller_sku
    """
    rows = conn.execute(text(sql), params).fetchall()
    return {
        normalize_offer_key("", r[0], r[1])[1:]: int(r[2] or 0)
        for r in rows
    }


def _fetch_purchase_pending_by_sku(conn, skus: List[str]) -> Dict[str, int]:
    """按 SKU 汇总有效待到货采购单的源 quantity_receive，不计已结单差额。"""
    if not skus:
        return {}
    placeholders = ",".join([f":k{i}" for i in range(len(skus))])
    params = {f"k{i}": v for i, v in enumerate(skus)}
    sql = f"""
        SELECT i.sku, COALESCE(SUM(GREATEST(i.quantity_receive, 0)), 0) AS pending
        FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.sku IN ({placeholders}) AND o.status = 2
          AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
          AND COALESCE(o.sub_status, 0) <> 7
        GROUP BY i.sku
    """
    rows = conn.execute(text(sql), params).fetchall()
    return {_normalize_sku_key(r[0]): int(r[1] or 0) for r in rows}




def fetch_sales_windows(conn, offers: List[OfferKey]) -> Dict[OfferKey, Dict[str, float]]:
    """按 (sid, ASIN, MSKU) 聚合 sale_all 7/14/30/90 天销量。"""
    offers = _unique_offer_keys(offers)
    if not offers:
        return {}
    offer_ph = ",".join([f"(:s{i}, :a{i}, :m{i})" for i in range(len(offers))])
    params: Dict[str, Any] = {}
    for i, (sid, asin, seller_sku) in enumerate(offers):
        params[f"s{i}"] = sid
        params[f"a{i}"] = asin
        params[f"m{i}"] = seller_sku
    sql = f"""
        SELECT
          sid, ASIN, MSKU,
          SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 6 DAY)  THEN CAST(Sales AS SIGNED) ELSE 0 END) AS s7,
          SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 13 DAY) THEN CAST(Sales AS SIGNED) ELSE 0 END) AS s14,
          SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 29 DAY) THEN CAST(Sales AS SIGNED) ELSE 0 END) AS s30,
          SUM(CAST(Sales AS SIGNED)) AS s90
        FROM sale_all
        WHERE (sid, ASIN, MSKU) IN ({offer_ph})
          AND order_time >= DATE_SUB(CURDATE(), INTERVAL 89 DAY)
          AND order_time < CURDATE() + INTERVAL 1 DAY
        GROUP BY sid, ASIN, MSKU
    """
    rows = conn.execute(text(sql), params).mappings().all()
    return {
        normalize_offer_key(r["sid"], r["ASIN"], r["MSKU"]): {
            "sales_7d": float(r["s7"] or 0),
            "sales_14d": float(r["s14"] or 0),
            "sales_30d": float(r["s30"] or 0),
            "sales_90d": float(r["s90"] or 0),
        }
        for r in rows
    }




def fetch_ad_on_asins(conn, offers: List[OfferKey]) -> set:
    """返回 set((sid, asin, seller_sku)),表示该 offer 有「商品广告」启用中。
    避坑:state 字段实际值是 '已启用',不是 '投放中'。"""
    offers = _unique_offer_keys(offers)
    if not offers:
        return set()
    offer_set = set(offers)
    params: Dict[str, Any] = {}
    offer_rows = []
    for i, (sid, asin, sku) in enumerate(offers):
        offer_rows.append(f"SELECT :s{i} AS sid, :a{i} AS asin, :m{i} AS sku")
        params.update({f"s{i}": sid, f"a{i}": asin, f"m{i}": sku})
    
    
    sql = f"""
        SELECT DISTINCT o.sid, o.asin, o.sku
        FROM ({' UNION ALL '.join(offer_rows)}) o
        STRAIGHT_JOIN amz_shop_list s ON s.sid = o.sid
        STRAIGHT_JOIN {sp_config_table()} r
          ON r.sku = o.sku COLLATE utf8mb4_0900_ai_ci
          AND r.asin_info = o.asin COLLATE utf8mb4_0900_ai_ci
          AND r.shop_name = s.Shop_Name
        WHERE r.state = '已启用'
          AND r.entity_level = '商品广告'
    """
    rows = conn.execute(text(sql), params).fetchall()
    return {
        key
        for r in rows
        if (key := normalize_offer_key(r[0], r[1], r[2])) in offer_set
    }




def fetch_purchase_plans_for_local_sku(conn, *, local_sku: str, year: Optional[int] = None) -> List[Dict[str, Any]]:
    """本地 SKU 级采购计划；指定 year 返回该年度完整记录，否则兼容最近50条。

    `erp_purchase_plans` 只有本地 SKU、没有店铺/offer 身份 —— 同一本地 SKU 多店共用时
    这是共享证据,不能归因到当前 ASIN。作废(status=-3)不算证据,其余状态全部保留:
    运营要看的正是「提过几次、各自走到哪一步」的完整链路。
    """
    sku = str(local_sku or "").strip()
    if not sku:
        return []
    rows = conn.execute(
        text(
            f"""
            SELECT plan_sn, sku, quantity_plan, create_time,
                   creator_real_name, status_text, plan_remark
            FROM erp_purchase_plans
            WHERE sku = :sku AND status <> -3
            {"AND create_time >= :year_start AND create_time < :year_end" if year else ""}
            ORDER BY create_time DESC, plan_sn DESC
            {"" if year else "LIMIT 50"}
            """
        ),
        {"sku": sku, "year_start": f"{year}-01-01", "year_end": f"{year + 1}-01-01"} if year else {"sku": sku},
    ).mappings().all()
    return [
        {
            "plan_sn": r["plan_sn"] or "",
            "sku": r["sku"] or "",
            "qty": int(r["quantity_plan"] or 0),
            "create_time": (
                r["create_time"].isoformat(sep=" ") if r["create_time"] else ""
            ),
            "creator": r["creator_real_name"] or "",
            "remark": r.get("plan_remark") or "",
            "status_text": r["status_text"] or "",
        }
        for r in rows
    ]


def fetch_ad_daily_for_offer(
    conn,
    *,
    shop_name: str,
    seller_sku: str,
    asin: str,
    days: int,
    end_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """单 offer 的商品广告逐日明细(`sp_report_daily`,只读)。

    `entity_level='商品广告'` 才是投到具体商品那一层(其余是广告活动/关键词/商品定向/
    竞价调整);该层带 sku(=Seller SKU)与 asin_info,配合 shop_name 即可精确到 offer。

    同一 offer 同一天可能分布在多个活动/广告组中，所以必须先按 report_date 汇总；
    否则逐日表会重复，activeDays 甚至可能大于窗口天数。查不到行只表示该来源在当前
    数据截止日前没有匹配记录，不能单独推断“从未投放”。
    """
    shop = str(shop_name or "").strip()
    sku = str(seller_sku or "").strip()
    if not shop or not sku:
        return []
    rows = conn.execute(
        text(
            """
            SELECT
              report_date,
              COALESCE(SUM(impressions), 0) AS impressions,
              COALESCE(SUM(clicks), 0) AS clicks,
              COALESCE(SUM(cost), 0) AS cost,
              COALESCE(SUM(sales), 0) AS sales,
              COALESCE(SUM(orders), 0) AS orders,
              COALESCE(SUM(units), 0) AS units
            FROM sp_report_daily
            WHERE shop_name = :shop
              AND entity_level = '商品广告'
              AND sku = :sku
              AND (:asin = '' OR asin_info = :asin)
              AND report_date >= DATE_SUB(COALESCE(:end_date, CURDATE()), INTERVAL :lookback DAY)
              AND report_date <= COALESCE(:end_date, CURDATE())
            GROUP BY report_date
            ORDER BY report_date
            """
        ),
        {
            "shop": shop,
            "sku": sku,
            "asin": str(asin or "").strip(),
            "lookback": max(int(days) - 1, 0),
            "end_date": str(end_date or "").strip() or None,
        },
    ).mappings().all()
    return [
        {
            "date": r["report_date"].isoformat() if r["report_date"] else "",
            "impressions": int(r["impressions"] or 0),
            "clicks": int(r["clicks"] or 0),
            "cost": float(r["cost"] or 0),
            "sales": float(r["sales"] or 0),
            "orders": int(r["orders"] or 0),
            "units": int(r["units"] or 0),
            "cpc": (
                float(r["cost"] or 0) / int(r["clicks"] or 0)
                if int(r["clicks"] or 0) > 0 else 0.0
            ),
            "cpa": (
                float(r["cost"] or 0) / int(r["orders"] or 0)
                if int(r["orders"] or 0) > 0 else None
            ),
            "acos": (
                float(r["cost"] or 0) / float(r["sales"] or 0)
                if float(r["sales"] or 0) > 0 else 0.0
            ),
        }
        for r in rows
    ]


def fetch_ad_snapshot_campaigns_for_offer(
    conn,
    *,
    shop_name: str,
    seller_sku: str,
    asin: str,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """读取 `sp_report` 的活动状态快照，不累加其重叠报表窗口。

    `sp_report.time` 是滚动区间，同一活动会有多份互相重叠的报表。第一阶段用精确
    offer 的商品广告行锁定 campaign_id；第二阶段只按这些 ID 回查广告活动层的最新
    状态/预算。该结果绝不能用于花费、销售额或 ACOS 汇总。
    """
    shop = str(shop_name or "").strip()
    sku = str(seller_sku or "").strip()
    product_asin = str(asin or "").strip()
    if not shop or not sku or not product_asin:
        return []

    rows = conn.execute(
        text(
            f"""
            WITH latest_product AS (
              SELECT campaign_id, MAX(updated_at) AS updated_at
              FROM {sp_config_table()}
              WHERE shop_name = :shop
                AND entity_level = '商品广告'
                AND sku = :sku
                AND asin_info = :asin
                AND campaign_id IS NOT NULL
                AND campaign_id <> ''
              GROUP BY campaign_id
            )
            SELECT
              p.campaign_id,
              MAX(NULLIF(p.ad_group_id, '')) AS ad_group_id,
              MAX(COALESCE(NULLIF(p.campaign_name, ''), NULLIF(p.campaign_name_info, '')))
                AS campaign_name,
              MAX(NULLIF(p.campaign_state_info, '')) AS campaign_state,
              GROUP_CONCAT(DISTINCT NULLIF(p.state, '') ORDER BY p.state SEPARATOR ' / ')
                AS ad_state,
              GROUP_CONCAT(
                DISTINCT NULLIF(p.ad_group_state_info, '')
                ORDER BY p.ad_group_state_info SEPARATOR ' / '
              ) AS ad_group_state,
              MAX(NULLIF(p.daily_budget, 0)) AS daily_budget,
              latest_product.updated_at,
              MAX(p.time) AS report_period
            FROM {sp_config_table()} p
            JOIN latest_product
              ON latest_product.campaign_id = p.campaign_id
             AND latest_product.updated_at = p.updated_at
            WHERE p.shop_name = :shop
              AND p.entity_level = '商品广告'
              AND p.sku = :sku
              AND p.asin_info = :asin
            GROUP BY p.campaign_id, latest_product.updated_at
            ORDER BY latest_product.updated_at DESC, p.campaign_id
            LIMIT :limit
            """
        ),
        {"shop": shop, "sku": sku, "asin": product_asin, "limit": int(limit)},
    ).mappings().all()

    product_campaigns: List[Dict[str, Any]] = []
    for row in rows:
        campaign_id = str(row["campaign_id"] or "").strip()
        if not campaign_id:
            continue
        budget = row["daily_budget"]
        try:
            daily_budget = float(budget) if budget not in (None, "") else None
        except (TypeError, ValueError):
            daily_budget = None
        if daily_budget is not None and daily_budget <= 0:
            daily_budget = None
        product_campaigns.append({
            "campaignId": campaign_id,
            "adGroupId": str(row["ad_group_id"] or "").strip(),
            "name": str(row["campaign_name"] or "").strip(),
            "reportedCampaignState": str(row["campaign_state"] or "").strip(),
            "adState": str(row["ad_state"] or "").strip(),
            "adGroupState": str(row["ad_group_state"] or "").strip(),
            "reportedDailyBudget": daily_budget,
            "productStateAt": (
                row["updated_at"].isoformat(sep=" ")
                if hasattr(row["updated_at"], "isoformat") else str(row["updated_at"] or "")
            ),
            "productReportPeriod": str(row["report_period"] or ""),
        })

    if not product_campaigns:
        return []

    
    
    campaign_params: Dict[str, Any] = {"shop": shop}
    placeholders = []
    for index, item in enumerate(product_campaigns):
        key = f"campaign_{index}"
        campaign_params[key] = item["campaignId"]
        placeholders.append(f":{key}")
    campaign_rows = conn.execute(
        text(
            f"""
            WITH ranked_campaigns AS (
              SELECT
                campaign_id,
                COALESCE(NULLIF(campaign_name, ''), NULLIF(campaign_name_info, ''))
                  AS campaign_name,
                NULLIF(state, '') AS campaign_state,
                daily_budget,
                updated_at,
                time AS report_period,
                ROW_NUMBER() OVER (
                  PARTITION BY campaign_id
                  ORDER BY updated_at DESC, created_at DESC, id DESC
                ) AS row_no
              FROM {sp_config_table()}
              WHERE shop_name = :shop
                AND entity_level = '广告活动'
                AND campaign_id IN ({','.join(placeholders)})
            )
            SELECT campaign_id, campaign_name, campaign_state, daily_budget,
                   updated_at, report_period
            FROM ranked_campaigns
            WHERE row_no = 1
            """
        ),
        campaign_params,
    ).mappings().all()
    campaign_level_by_id: Dict[str, Dict[str, Any]] = {}
    for row in campaign_rows:
        campaign_id = str(row["campaign_id"] or "").strip()
        if campaign_id and campaign_id not in campaign_level_by_id:
            campaign_level_by_id[campaign_id] = dict(row)

    campaigns: List[Dict[str, Any]] = []
    for item in product_campaigns:
        campaign_row = campaign_level_by_id.get(item["campaignId"])
        campaign_budget = campaign_row.get("daily_budget") if campaign_row else None
        try:
            campaign_budget = (
                float(campaign_budget) if campaign_budget not in (None, "") else None
            )
        except (TypeError, ValueError):
            campaign_budget = None
        if campaign_budget is not None and campaign_budget <= 0:
            campaign_budget = None
        campaign_state = str(
            (campaign_row or {}).get("campaign_state")
            or item["reportedCampaignState"]
            or item["adState"]
            or ""
        ).strip()
        state_at_value = (
            (campaign_row or {}).get("updated_at") or item["productStateAt"]
        )
        state_at = (
            state_at_value.isoformat(sep=" ")
            if isinstance(state_at_value, datetime) else str(state_at_value or "")
        )
        campaigns.append({
            "campaignId": item["campaignId"],
            "adGroupId": item["adGroupId"],
            "name": str(
                (campaign_row or {}).get("campaign_name") or item["name"] or ""
            ).strip(),
            "state": campaign_state,
            "stateLevel": "campaign" if campaign_row else "advertised_product",
            "adState": item["adState"],
            "adGroupState": item["adGroupState"],
            "dailyBudget": campaign_budget or item["reportedDailyBudget"],
            "stateSource": "sp_report",
            "stateAt": state_at,
            "productStateAt": item["productStateAt"],
            "reportPeriod": str(
                (campaign_row or {}).get("report_period")
                or item["productReportPeriod"]
                or ""
            ),
        })
    return campaigns


def fetch_ad_source_freshness(conn, *, shop_name: str) -> Dict[str, Optional[str]]:
    """返回店铺级广告同步水位，用于区分“未匹配”与“来源多久没更新”。"""
    shop = str(shop_name or "").strip()
    if not shop:
        return {
            "dailyDataCutoff": None,
            "dailySyncedAt": None,
            "snapshotSyncedAt": None,
        }

    daily = conn.execute(
        text(
            """
            SELECT MAX(report_date) AS data_cutoff, MAX(updated_at) AS synced_at
            FROM sp_report_daily
            WHERE shop_name = :shop AND entity_level = '商品广告'
            """
        ),
        {"shop": shop},
    ).mappings().first()
    snapshot = conn.execute(
        text(
            f"""
            SELECT MAX(updated_at) AS synced_at
            FROM {sp_config_table()}
            WHERE shop_name = :shop AND entity_level IN ('商品广告', '广告活动')
            """
        ),
        {"shop": shop},
    ).mappings().first()

    def _text(value: Any) -> Optional[str]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value.isoformat(sep=" ")
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    return {
        "dailyDataCutoff": _text(daily["data_cutoff"] if daily else None),
        "dailySyncedAt": _text(daily["synced_at"] if daily else None),
        "snapshotSyncedAt": _text(snapshot["synced_at"] if snapshot else None),
    }




def fetch_shipping_for_listing_sku(
    conn,
    *,
    sid: str,
    seller_sku: str,
    local_sku: str,
    asin: str = "",
    year: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """店铺 + listing SKU 级发货计划；指定 year 返回年度完整记录，否则最多50条。

    sku_details 没有可稳定归因的 ASIN/sid/offer 身份或签收日期，因此只能用
    上游 offer 的 SID 对应店铺 + listing SKU 收窄。结果是共享证据，不能声称
    属于当前 ASIN/Seller SKU；响应元数据会明确这一事实边界。"""
    shipping_sku = str(local_sku or seller_sku or "").strip()
    if not shipping_sku:
        return []
    rows = conn.execute(text(_shipping_plan_sql(year=year)), {
        "sid": str(sid), "shipping_sku": shipping_sku,
        **({"year_start": f"{year}-01-01", "year_end": f"{year + 1}-01-01"} if year else {}),
    }).mappings().all()
    return _normalize_shipping_plans(rows)


def fetch_shipping_for_listing_skus(conn, targets):
    """Batch authorized (SID, local SKU or Seller SKU) plans, 50 per identity.

    Keep each identity's ORDER/LIMIT inside its derived table; a global LIMIT
    would silently hide plans for other products. No cross-store SKU fallback.
    """
    keys = list(dict.fromkeys(
        (str(sid), str(local_sku or seller_sku or "").strip())
        for sid, seller_sku, local_sku in targets if sid and (local_sku or seller_sku)
    ))
    result = {key: [] for key in keys}
    for offset in range(0, len(keys), 25):
        batch = keys[offset:offset + 25]
        params, queries = {}, []
        for index, (sid, sku) in enumerate(batch):
            params[f"ship_sid{index}"] = sid
            params[f"ship_sku{index}"] = sku
            sql = _shipping_plan_sql().replace(":shipping_sku", f":ship_sku{index}").replace(":sid", f":ship_sid{index}")
            queries.append(f"SELECT {index} AS target_index, plan.* FROM ({sql}) plan")
        grouped = {index: [] for index in range(len(batch))}
        for row in conn.execute(text(" UNION ALL ".join(queries)), params).mappings().all():
            item = dict(row)
            grouped[item.pop("target_index")].append(item)
        for index, key in enumerate(batch):
            result[key] = _normalize_shipping_plans(grouped[index])
    return result


def _shipping_plan_sql(year=None):
    return f"""
        SELECT
          sd.serial_number                                      AS serial_number,
          sd.delivery_store                                     AS shop_code,
          sd.delivery_date                                      AS ship_date,
          sp.start_time                                         AS plan_date,
          COALESCE(NULLIF(sd.actual_quantity, 0), sd.plan_quantity, 0) AS qty,
          sd.actual_quantity                                    AS actual_qty,
          sd.plan_quantity                                      AS plan_qty,
          sp.end_time                                           AS approved_at,
          sp.transport_mode                                     AS transport_mode,
          sd.sku_code                                           AS sku,
          sd.msku                                               AS msku,
          sd.fnsku                                              AS fnsku,
          ''                                                    AS product_name,
          sp.status           AS sp_status,
          sp.current_node     AS sp_current_node,
          NULL                AS carrier,
          sd.transport_channel AS channel,
          sp.raw_data AS channel_raw_data,
          NULL                AS unit_price,
          NULL                AS sign_date,
          (
            SELECT GROUP_CONCAT(DISTINCT afi.fba_code ORDER BY afi.id SEPARATOR '||')
            FROM amz_fba_info afi
            WHERE afi.instance_code = sp.instance_code
              AND afi.store_name = sd.delivery_store
          )                   AS fba_codes
        FROM sku_details sd
        JOIN amz_shop_list shop
          ON shop.sid = :sid AND shop.Shop_Name = sd.delivery_store
        LEFT JOIN shipping_process sp ON sp.serial_number = sd.serial_number
        WHERE sd.sku_code = :shipping_sku
        {"AND sd.delivery_date >= :year_start AND sd.delivery_date < :year_end" if year else ""}
        ORDER BY sd.delivery_date DESC, sd.serial_number DESC
        {"" if year else "LIMIT 50"}
    """


def _normalize_shipping_plans(rows):
    result = []
    for raw in rows:
        row = _map_shipping_status(dict(raw))
        from .shipping_channel import channel_evidence
        row["channel_evidence"] = channel_evidence(
            row.pop("channel_raw_data", None), row.get("shop_code"),
            row.get("channel"), row.get("transport_mode"),
        )
        row["fba_codes"] = [
            code for code in str(row.get("fba_codes") or "").split("||") if code
        ]
        if str(row.get("sp_status") or "").upper() == "APPROVED":
            progress = {
                "stage": "unknown",
                "label": "Amazon 货件状态待查询",
                "eta": None,
                "date_basis": "amazon_shipment",
            }
        else:
            progress = classify_shipping_progress(
                status=row.get("sp_status"),
                actual_qty=row.get("actual_qty"),
                plan_qty=row.get("plan_qty"),
                delivery_date=row.get("ship_date"),
                approved_at=row.get("approved_at"),
                transport_mode=row.get("transport_mode") or "",
                transport_channel=row.get("channel") or "",
                shop=row.get("shop_code") or "",
            )
        row.update({
            "progress_stage": progress["stage"],
            "progress_label": progress["label"],
            "progress_eta": progress["eta"],
            "progress_date_basis": progress["date_basis"],
            **({"progress_overdue_days": progress["overdue_days"]}
               if progress.get("overdue_days") is not None else {}),
            **({"progress_receipt": progress["receipt"]} if progress.get("receipt") else {}),
        })
        result.append(row)
    return result


def _map_shipping_status(row: Dict[str, Any]) -> Dict[str, Any]:
    """按现役 shipping_process 状态映射；不虚构签收或出库结果。"""
    sp_status = row.get("sp_status")
    sp_node = row.get("sp_current_node") or ""

    if sp_status == "APPROVED":
        label, color = "已批准全流程", "success"
    elif sp_status == "CANCELED":
        label, color = "已取消", "info"
    elif sp_status == "REJECTED":
        label, color = "已拒绝", "danger"
    elif sp_status == "PENDING":
        if "物流" in sp_node:
            label, color = "物流审批中", "warning"
        elif "配货" in sp_node:
            label, color = "配货审批中", "primary"
        elif "打包" in sp_node:
            label, color = "打包审批中", "primary"
        elif "发票" in sp_node:
            label, color = "待发票", "primary"
        else:
            label, color = "审批中", "warning"
    elif row.get("ship_date"):
        label, color = "已登记发货计划", "info"
    else:
        label, color = "未知", "info"

    row["status_label"] = label
    row["status_color"] = color
    
    row["country"] = ""
    return row




def translate_portal_names_to_sids(conn, portal_names: List[str]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    if not portal_names:
        return []
    placeholders = ",".join([f":n{i}" for i in range(len(portal_names))])
    params = {f"n{i}": v for i, v in enumerate(portal_names)}
    sql = f"SELECT DISTINCT sid FROM amz_shop_list WHERE Shop_Name IN ({placeholders})"
    rows = conn.execute(text(sql), params).fetchall()
    return [str(r[0]) for r in rows if r[0] is not None]




import re

_IMG_SIZE_RE = re.compile(r"\._SL\d+_")


def _upgrade_image_url(url: Optional[str]) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    if not url:
        return url
    url = url.replace("m.media-amazon.com", "images-cn.ssl-images-amazon.cn")
    url = _IMG_SIZE_RE.sub("._SL1000_", url)
    return url
