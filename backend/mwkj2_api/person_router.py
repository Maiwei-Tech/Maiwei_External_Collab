"""See the collaboration README for environment and data scope."""
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from perf_cache import cached_endpoint

from database import get_db
from auth.models import User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user

from mwkj2_api.inventory_router import (
    _resolve_sid_filter,
    _sid_in_clause,
    _in_clause,
    _get_engine,
    connect_with_retry,
)
from portal.menu_access import require_amz_access

from mwkj2_api.dashboard_shop_scope import bind_dashboard_shops, dashboard_shops

router = APIRouter(
    prefix="/api", tags=["mwkj2-person"],
    dependencies=[Depends(require_amz_access), Depends(bind_dashboard_shops)],
)


@router.get("/person-top-products")
@cached_endpoint(ttl=600, share_admin=False)
def person_top_products(
    person: Optional[str] = None, group_type: str = Query("all", pattern="^(all|jp|ph)$"),
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db),
):
    from .person_top_products import load_top_products
    with connect_with_retry(_get_engine()) as conn:
        sids = _resolve_sid_filter(current_user, db, conn)
        return load_top_products(conn, (person or '').strip(), sids, group_type, datetime.now())


@router.get("/person-inventory-overview")
@cached_endpoint(ttl=600, share_admin=False)
def person_inventory_overview(
    person: Optional[str] = None, group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db),
):
    from .person_inventory import build_overview, load_overview
    now = datetime.now()
    if not person or person.strip() == "all":
        return build_overview([], [], [], now)
    with connect_with_retry(_get_engine()) as conn:
        sids = _resolve_sid_filter(current_user, db, conn)
        if sids == []:
            return build_overview([], [], [], now)
        return load_overview(conn, person.strip(), sids, group_type, now)














@router.get("/person-keyword-acos")
@cached_endpoint(ttl=600)
def person_keyword_acos(
    person: Optional[str] = None,
    shop: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    limit: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    
    if not person or person == "all":
        return []

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []

        
        
        params: Dict[str, Any] = {"person": person}
        where_sql = "WHERE g.person_in_charge = :person"
        if shop:
            where_sql += " AND g.shop = :shop"
            params["shop"] = shop
        if startDate and endDate:
            where_sql += " AND g.report_date >= :sd AND g.report_date <= :ed"
            params["sd"] = startDate
            params["ed"] = endDate
        
        where_sql += _sid_in_clause(sid_filter, params, "g.sid", "scope")

        parsed_limit = max(1, min(int(limit) if limit else 50, 200))
        params["lim"] = parsed_limit

        rows = conn.execute(text(f"""
            SELECT
                g.asin AS asin,
                g.keyword_text AS keyword,
                MIN(g.report_date) AS startDate,
                MAX(g.report_date) AS endDate,
                SUM(CAST(g.impressions AS UNSIGNED)) AS totalImpressions,
                SUM(CAST(g.clicks AS UNSIGNED)) AS totalClicks,
                SUM(CAST(g.cost AS DECIMAL(10,2))) AS totalCost,
                SUM(CAST(g.sales AS DECIMAL(10,2))) AS totalSales,
                SUM(CAST(g.units AS UNSIGNED)) AS totalUnits,
                CASE
                    WHEN SUM(CAST(g.sales AS DECIMAL(10,2))) = 0 THEN 0.00
                    ELSE ROUND((SUM(CAST(g.cost AS DECIMAL(10,2))) / SUM(CAST(g.sales AS DECIMAL(10,2)))) * 100, 2)
                END AS acos,
                COALESCE(li.small_image_url, '') AS productImageUrl
            FROM guanjianci g
            LEFT JOIN (
                SELECT asin, COALESCE(MAX(small_image_url), '') AS small_image_url
                FROM listing
                GROUP BY asin
            ) li ON g.asin = li.asin
            {where_sql}
            GROUP BY g.asin, g.keyword_text, li.small_image_url
            ORDER BY g.asin ASC, acos DESC
            LIMIT :lim
        """), params).mappings().all()

        
        return [dict(r) for r in rows]













def _user_display_names(user: User, db: Session) -> set:
    """当前用户的姓名集合(full_name + 别名,取 `|` 之前归一化),用于按 person 身份收口。"""
    from auth.models import UserAlias
    names = set()
    fn = (user.full_name or '').split('|')[0].strip()
    if fn:
        names.add(fn)
    for ua in db.query(UserAlias).filter(UserAlias.user_id == user.id).all():
        a = (ua.alias or '').split('|')[0].strip()
        if a:
            names.add(a)
    return names


@router.get("/zhuyulin-key-products")
@cached_endpoint(ttl=600)
def zhuyulin_key_products(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    
    target_parent_asins = ["B0DEMO8863", "B0DEMO2D32", "B0DEMO3732", "B0DEMO4816", "B0DEMO4B3C"]

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        
        
        
        if not is_admin(current_user) and "演示人员017" not in _user_display_names(current_user, db):
            return []

        
        
        p1: Dict[str, Any] = {}
        selected_scope = sid_filter if dashboard_shops.get() is not None else None
        if selected_scope == []:
            return []
        listing_scope = _sid_in_clause(selected_scope, p1, "sid", "key_listing")
        sales_scope = _sid_in_clause(selected_scope, p1, "sa.sid", "key_sales")
        stock_scope = _sid_in_clause(selected_scope, p1, "f.sid", "key_stock")
        ph_from = _in_clause(target_parent_asins, p1, "pf")     
        ph_sa = _in_clause(target_parent_asins, p1, "ps")       
        ph_fb = _in_clause(target_parent_asins, p1, "pb")       
        
        field_args = _in_clause(target_parent_asins, p1, "pord")
        today_start = datetime.combine(datetime.now().date(), datetime.min.time())
        p1.update({
            "sales_7d_start": today_start - timedelta(days=7),
            "today_start": today_start,
            "yesterday_start": today_start - timedelta(days=1),
            "before_yesterday_start": today_start - timedelta(days=2),
        })

        rows = conn.execute(text(f"""
            SELECT
                ta.parent_asin AS ASIN,
                MAX(COALESCE(li.local_name, li.item_name, '')) AS productName,
                COALESCE(SUM(fs.total_fba_stock), 0) AS fbaStock,
                COALESCE(SUM(sa.total_7d_sales), 0) AS totalSales7d,
                ROUND(COALESCE(SUM(sa.total_7d_sales)/7, 0), 2) AS avgDailySales,
                ROUND(
                    CASE
                        WHEN COALESCE(SUM(sa.total_7d_sales), 0) = 0 THEN 0
                        ELSE COALESCE(SUM(fs.total_fba_stock), 0) / (SUM(sa.total_7d_sales)/7)
                    END,
                    2
                ) AS supplyDays,
                COALESCE(SUM(sa.yesterday_sales), 0) AS yesterdaySales,
                COALESCE(SUM(sa.before_yesterday_sales), 0) AS beforeYesterdaySales,
                MAX(li.small_image_url) AS small_image_url
            FROM
                (SELECT DISTINCT parent_asin, asin FROM listing WHERE parent_asin IN ({ph_from}) {listing_scope}) ta
            LEFT JOIN
                (SELECT
                    sa.ASIN,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= :sales_7d_start
                        AND sa.order_time < :today_start
                        THEN sa.sales
                        ELSE 0
                    END), 0) AS total_7d_sales,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= :yesterday_start
                        AND sa.order_time < :today_start
                        THEN sa.sales
                        ELSE 0
                    END), 0) AS yesterday_sales,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= :before_yesterday_start
                        AND sa.order_time < :yesterday_start
                        THEN sa.sales
                        ELSE 0
                    END), 0) AS before_yesterday_sales
                 FROM sale_all sa
                 WHERE sa.ASIN IN (SELECT asin FROM listing WHERE parent_asin IN ({ph_sa}))
                   {sales_scope}
                   AND sa.order_time >= :sales_7d_start
                   AND sa.order_time < :today_start
                 GROUP BY sa.ASIN) sa ON ta.asin = sa.ASIN
            LEFT JOIN
                (SELECT
                    f.ASIN,
                    SUM(CAST(COALESCE(f.FBA_Available, 0) AS UNSIGNED)) AS total_fba_stock
                 FROM fba f
                 WHERE f.ASIN IN (SELECT asin FROM listing WHERE parent_asin IN ({ph_fb}))
                   {stock_scope}
                 GROUP BY f.ASIN) fs ON ta.asin = fs.ASIN
            LEFT JOIN
                (SELECT asin, MAX(local_name) as local_name, MAX(item_name) as item_name, MAX(small_image_url) as small_image_url
                 FROM listing
                 WHERE marketplace = '英国' {listing_scope}
                 GROUP BY asin) li ON ta.asin = li.asin
            GROUP BY ta.parent_asin
            ORDER BY FIELD(ta.parent_asin, {field_args})
        """), p1).mappings().all()

        
        p2: Dict[str, Any] = {}
        rank_scope = _sid_in_clause(selected_scope, p2, "sid", "key_rank")
        ph_rank = _in_clause(target_parent_asins, p2, "pr")
        rank_rows = conn.execute(text(f"""
            SELECT parent_asin, seller_rank, seller_category, small_rank
            FROM listing
            WHERE parent_asin IN ({ph_rank}) AND marketplace = '英国' AND seller_rank IS NOT NULL AND seller_rank != ''
              {rank_scope}
            GROUP BY parent_asin, seller_rank, seller_category, small_rank
            ORDER BY CAST(seller_rank AS UNSIGNED) ASC
        """), p2).mappings().all()

        
        rank_map: Dict[str, Dict[str, Any]] = {}
        for row in rank_rows:
            pa = row["parent_asin"]
            if pa not in rank_map:
                rank_map[pa] = {
                    "seller_rank": row["seller_rank"],
                    "seller_category": row["seller_category"],
                    "small_rank": row["small_rank"],
                }

        result = []
        for r in rows:
            d = dict(r)
            yesterday_sales = float(d.get("yesterdaySales") or 0)
            before_yesterday_sales = float(d.get("beforeYesterdaySales") or 0)

            
            if before_yesterday_sales > 0:
                growth: Any = f"{((yesterday_sales - before_yesterday_sales) / before_yesterday_sales * 100):.1f}"
            elif yesterday_sales > 0:
                growth = 100
            else:
                growth = 0

            r_data = rank_map.get(d["ASIN"], {})
            d["yoyGrowth"] = growth
            d["seller_rank"] = r_data.get("seller_rank") or ""
            d["seller_category"] = r_data.get("seller_category") or ""
            d["small_rank"] = r_data.get("small_rank") or ""
            result.append(d)

        return result
