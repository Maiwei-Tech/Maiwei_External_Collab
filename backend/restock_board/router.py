"""See the collaboration README for environment and data scope."""
import json
from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Body, Depends, Query, HTTPException
from sqlalchemy import text, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from db_url import build_board_db_url
from database import get_db
from auth.models import User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user
from stores.acl import get_user_visible_store_ids
from stores.models import Store
from portal.menu_access import require_any_menu
from .operator_keywords import normalize_keywords, save_keywords
from .market_keywords import load_keywords
from .target_days import DaysIdentity, DaysWrite
from .arrival_compensation import ArrivalCompensationReport, arrival_compensation

from .queries import (
    fetch_listings_with_inventory,
    fetch_sales_windows,
    fetch_ad_on_asins,
    fetch_ad_daily_for_offer,
    fetch_ad_snapshot_campaigns_for_offer,
    fetch_ad_source_freshness,
    fetch_purchase_plans_for_local_sku,
    fetch_shipping_for_listing_sku,
    normalize_offer_key,
    translate_portal_names_to_sids,
)
from .rules import compute_urgency, make_advice, URGENCY_COLORS
from .first_available import fetch_first_available_dates, first_available_key
from .amazon_ads import fetch_offer_campaigns as fetch_amazon_ads_offer_campaigns
from .ad_changes import fetch_ad_changes
from .ad_history import load_context as load_ad_history_context, fetch_history as fetch_official_ad_history
from .customer_feedback import fetch_public_reviews, fetch_review_insights
from .copy_translation import translate_copy_bundle, translate_review_bundle
from .listing_evidence import (
    action_event, fetch_offer_actions, json_object, local_time,
    safe_image_url, verified_copy, workspace_copy,
)

router = APIRouter(prefix="/api/restock-board", tags=["铺货BI看板"])


@router.get("/ad-insights")
def ad_insights(sid: str, asin: str, seller_sku: str, verify_targets: bool = False,
                current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
                db: Session = Depends(get_db)):
    from .ad_insights import load_insights
    sid, asin, seller_sku = sid.strip(), asin.strip().upper(), seller_sku.strip()
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and sid not in {str(v) for v in allowed}:
            raise HTTPException(403, "无权访问该店铺")
        offer = _resolve_listing_evidence_offer(conn, asin, sid, seller_sku, "")
        report = load_insights(conn, offer['shop_name'], offer['asin'], offer['seller_sku'])
        auth = load_ad_history_context(conn, offer)[0] if verify_targets else None
    if verify_targets:
        from .ad_target_checks import verify, cached_check
        report['targetCheck'] = verify(auth, asin, seller_sku, [r['term'] for r in report['terms']])
        cached_check(offer['shop_name'], asin, seller_sku, report['targetCheck'])
    return report


@router.post("/inventory-refresh")
def refresh_offer_inventory(
    sid: str = Query(..., min_length=1, max_length=32),
    asin: str = Query(..., min_length=1, max_length=16),
    seller_sku: str = Query(..., min_length=1, max_length=128),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    """Manually refresh one authorized offer; never rewrite the scheduled snapshot."""
    from .jingpu_inventory import fetch_jingpu_inventory
    sid, asin, seller_sku = sid.strip(), asin.strip().upper(), seller_sku.strip()
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and sid not in {str(v) for v in allowed}:
            raise HTTPException(403, "无权访问该店铺")
        offer = _resolve_listing_evidence_offer(conn, asin, sid, seller_sku, "")
    result = fetch_jingpu_inventory(offer['sid'], offer['asin'], offer['seller_sku'],
                                   offer['shop_name'], refresh=True)
    if not result['inventoryEvidence']['available']:
        raise HTTPException(502, result['inventoryEvidence']['note'])
    return result




_business_engine = None

import time as _time



_AD_VERIFY_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_AD_VERIFY_CACHE_TTL = 600.0
_AD_VERIFY_CACHE_MAX_ENTRIES = 64
_AD_VERIFY_CACHE_LOCK = Lock()


def _ad_verify_cache_get(key):
    with _AD_VERIFY_CACHE_LOCK:
        value = _AD_VERIFY_CACHE.get(key)
        if not value:
            return None
        if (_time.time() - value[0]) >= _AD_VERIFY_CACHE_TTL:
            del _AD_VERIFY_CACHE[key]
            return None
        _AD_VERIFY_CACHE.move_to_end(key)
        return value[1]


def _ad_verify_cache_set(key, value):
    with _AD_VERIFY_CACHE_LOCK:
        _AD_VERIFY_CACHE[key] = (_time.time(), value)
        _AD_VERIFY_CACHE.move_to_end(key)
        while len(_AD_VERIFY_CACHE) > _AD_VERIFY_CACHE_MAX_ENTRIES:
            _AD_VERIFY_CACHE.popitem(last=False)


def _get_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(
            build_board_db_url(charset=True), pool_pre_ping=True, pool_recycle=1800,
            pool_size=5, max_overflow=0, pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "init_command": "SET SESSION MAX_EXECUTION_TIME=30000",
                "read_timeout": 35,
                "write_timeout": 10,
            },
        )
    return _business_engine


def _workbench_image_url(value: Any) -> str:
    """Apply the same public-image rule used by the Listing workbench detail."""
    url = safe_image_url(value)
    low = url.lower()
    if not url or "open.feishu.cn" in low or "larksuite" in low:
        return ""
    return url if low.startswith(("http://", "https://")) else ""


def _build_workbench_image_payload(
    main_candidates: List[Dict[str, Any]],
    artwork_rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Return the workbench's one-main-plus-artwork view, not raw source rows."""
    items: List[Dict[str, Any]] = []
    seen = set()
    for candidate in main_candidates:
        url = _workbench_image_url(candidate.get("image_url"))
        if not url:
            continue
        seen.add(url)
        items.append(
            {
                "id": f"main:{candidate.get('id') or candidate.get('source') or 'catalog'}",
                "url": url,
                "imageType": "main",
                "isPrimary": True,
            }
        )
        break
    main_count = len(items)
    for row in artwork_rows:
        url = _workbench_image_url(row.get("image_url"))
        if not url or url in seen:
            continue
        seen.add(url)
        items.append(
            {
                "id": f"artwork:{row.get('id') or len(items)}",
                "url": url,
                "imageType": "artwork",
                "isPrimary": False,
            }
        )
    return {
        "total": len(items),
        "mainCount": main_count,
        "artworkCount": len(items) - main_count,
        "primaryReady": bool(main_count),
        "items": items,
    }




def _resolve_user_sid_filter(
    current_user: User,
    db: Session,
    business_conn,
    explicit_store_id: Optional[int] = None,
) -> Optional[List[str]]:
    """返回业务库 sid 列表 (varchar) 用于 WHERE.

    None  = admin / 不限制
    []    = 普通员工无可见店铺 → 调用方应短路返回空
    list  = 限制
    """
    
    if explicit_store_id is not None:
        if not is_admin(current_user):
            visible_ids = get_user_visible_store_ids(current_user, db)
            if explicit_store_id not in visible_ids:
                raise HTTPException(403, "无权访问该店铺")
        store = db.query(Store).filter(Store.id == explicit_store_id).first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        sids = translate_portal_names_to_sids(business_conn, [store.name])
        return sids if sids else []

    
    if is_admin(current_user):
        return None  

    visible_ids = get_user_visible_store_ids(current_user, db)
    if not visible_ids:
        return []
    portal_names = [
        s.name for s in db.query(Store).filter(Store.id.in_(visible_ids)).all()
    ]
    if not portal_names:
        return []
    return translate_portal_names_to_sids(business_conn, portal_names)




def _enrich_row(
    row: Dict[str, Any],
    sales_map: Dict[tuple, Dict[str, float]],
    ad_set: set,
) -> Dict[str, Any]:
    asin = row["asin"]
    offer_key = normalize_offer_key(row["sid"], asin, row.get("seller_sku"))
    sales = sales_map.get(offer_key, {})

    
    
    sales_7d = int(sales.get("sales_7d", 0))
    sales_14d = int(sales.get("sales_14d", 0))
    sales_30d = int(sales.get("sales_30d", 0))
    sales_90d = int(sales.get("sales_90d", 0))
    avg_7d, avg_14d, avg_30d = sales_7d / 7, sales_14d / 14, sales_30d / 30

    fba_total_available = bool(row.get("fba_total_available", True))
    fba_current = int(
        row.get("fba_current", row.get("fba_total")) or 0
    ) if fba_total_available else 0
    fba_inbound = int(row.get("fba_inbound") or 0) if fba_total_available else 0

    if fba_total_available:
        covered_7d = (fba_current / avg_7d) if avg_7d > 0 else None
        covered_14d = (fba_current / avg_14d) if avg_14d > 0 else None
        covered_30d = (fba_current / avg_30d) if avg_30d > 0 else None
    else:
        covered_7d = covered_14d = covered_30d = None

    velocity = (avg_7d / avg_30d) if avg_30d > 0 else 0

    ad_on = offer_key in ad_set
    if fba_total_available and sales_30d <= 0:
        urgency, label = 1, "暂无销量"
        advice = {
            "stock": "近30天无销量，先核实商品状态与需求",
            "price": "暂无销量依据，暂不建议调价",
            "ad": "暂无销量依据，先核实广告表现",
        }
    elif fba_total_available:
        urgency, label = compute_urgency(covered_7d, velocity, has_stock=fba_current > 0)
        advice = make_advice(
            urgency,
            ad_on,
            velocity,
            fba_current,
            in_transit_qty=fba_inbound,
        )
    else:
        
        
        urgency, label = 3, "库存待核实"
        advice = {
            "stock": "领星 FBA 店铺组未匹配，请先核实店铺 / ASIN / Seller SKU",
            "price": "库存未确认，暂不建议调价",
            "ad": "库存未确认，暂不建议调整广告",
        }

    
    shelf_days = None
    open_date = row.get("open_date")
    if open_date:
        try:
            from datetime import datetime as _dt, date as _date
            d = open_date
            if isinstance(d, str):
                
                for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
                    try:
                        d = _dt.strptime(open_date.strip(), fmt).date()
                        break
                    except ValueError:
                        continue
            if isinstance(d, _date):
                shelf_days = (_date.today() - d).days
        except Exception:
            shelf_days = None

    def _safe_round(v, n=1):
        if v is None or v == float("inf"):
            return None
        return round(v, n)

    return {
        "asin": asin,
        "sid": row["sid"],
        "shop_name": row.get("shop_name"),
        "seller_sku": row["seller_sku"],
        "local_sku": row["local_sku"],
        "title": row["title"],
        "product_name": row.get("product_name"),
        "image_url": row["image_url"],
        "marketplace": row["marketplace"],
        "shelf_days": shelf_days,
        "fba_total": fba_current if fba_total_available else None,
        "fba_current": fba_current if fba_total_available else None,
        "fba_inbound": fba_inbound if fba_total_available else None,
        "fba_planned": row.get("fba_planned") if fba_total_available else None,
        "fba_total_available": fba_total_available,
        "fba_source": row.get("fba_source", "fba_v2_seller_group"),
        "fba_breakdown_complete": row.get("fba_breakdown_complete", True),
        "fba_breakdown": row["fba_breakdown"],
        "fba_scope": row.get("fba_scope"),
        "local_qty": row["local_qty"],
        "local_qty_available": row.get("local_qty_available", False),
        "local_qty_scope": row.get("local_qty_scope", "asin_seller_sku"),
        "local_qty_store_attribution": row.get(
            "local_qty_store_attribution", False
        ),
        "purchase_pending": row["purchase_pending"],
        "sales_7d": sales_7d,
        "sales_14d": sales_14d,
        "sales_30d": sales_30d,
        "sales_90d": sales_90d,
        "avg_7d": round(avg_7d, 2),
        "avg_14d": round(avg_14d, 2),
        "avg_30d": round(avg_30d, 2),
        "covered_7d": _safe_round(covered_7d),
        "covered_14d": _safe_round(covered_14d),
        "covered_30d": _safe_round(covered_30d),
        "velocity": round(velocity, 2),
        "urgency": urgency,
        "urgency_label": label,
        "urgency_color": URGENCY_COLORS.get(urgency, "muted"),
        "ad_on": ad_on,
        "advice": advice,
    }




@router.get("/detail/{asin}")
def detail(
    asin: str,
    sid: Optional[str] = None,
    seller_sku: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """单 offer 详细;旧调用仅在可见范围内唯一命中时兼容。"""
    requested_asin = str(asin or "").strip().upper()
    if not requested_asin:
        raise HTTPException(400, "asin 必须是非空值")
    if (sid is None) != (seller_sku is None):
        raise HTTPException(400, "sid 和 seller_sku 必须同时提供")

    exact = sid is not None
    target_sid = str(sid).strip() if sid is not None else None
    target_seller_sku = str(seller_sku).strip() if seller_sku is not None else None
    if exact and (not target_sid or not target_seller_sku):
        raise HTTPException(400, "sid 和 seller_sku 必须是非空值")

    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")

        allowed_sids = None if sid_filter is None else {str(v) for v in sid_filter}
        
        if exact and allowed_sids is not None and target_sid not in allowed_sids:
            raise HTTPException(403, "无权访问该店铺")

        params: Dict[str, Any] = {"asin": requested_asin}
        clauses = [
            "UPPER(TRIM(l.asin)) = :asin",
            "l.status = '1'",
            "l.is_delete = '0'",
        ]
        if exact:
            clauses.extend([
                "l.sid = :target_sid",
                "LOWER(TRIM(l.seller_sku)) = :target_seller_sku",
            ])
            params["target_sid"] = target_sid
            params["target_seller_sku"] = target_seller_sku.casefold()
        elif allowed_sids is not None:
            sid_params = []
            for i, visible_sid in enumerate(sorted(allowed_sids)):
                name = f"visible_sid_{i}"
                params[name] = visible_sid
                sid_params.append(f":{name}")
            clauses.append(f"l.sid IN ({','.join(sid_params)})")

        candidates = conn.execute(text(f"""
            SELECT DISTINCT l.sid, l.seller_sku
            FROM listing l
            WHERE {' AND '.join(clauses)}
            ORDER BY l.sid, l.seller_sku
        """), params).mappings().all()
        offers = list(dict.fromkeys(
            (str(r["sid"]), str(r["seller_sku"] or "")) for r in candidates
        ))
        if not offers:
            raise HTTPException(404, "ASIN 不存在或指定 offer 已下架")
        
        if allowed_sids is not None and any(row_sid not in allowed_sids for row_sid, _ in offers):
            raise HTTPException(403, "无权查看该 offer")
        if exact:
            requested_key = normalize_offer_key(
                target_sid, requested_asin, target_seller_sku
            )
            returned_keys = [
                normalize_offer_key(row_sid, requested_asin, row_sku)
                for row_sid, row_sku in offers
            ]
            if returned_keys != [requested_key]:
                raise HTTPException(404, "未找到指定 offer")
        if not exact and len(offers) > 1:
            raise HTTPException(
                409,
                "ASIN 在可见店铺中对应多个 offer，请同时传入 sid 和 seller_sku",
            )

        target_sid, target_seller_sku = offers[0]

        
        listings = fetch_listings_with_inventory(
            conn,
            sid_filter=[target_sid],
            limit=2,
            exact_asin=requested_asin,
            exact_seller_sku=target_seller_sku,
        )
        target_offer_key = normalize_offer_key(
            target_sid, requested_asin, target_seller_sku
        )
        listings = [
            item for item in listings
            if normalize_offer_key(
                item["sid"], item["asin"], item.get("seller_sku")
            ) == target_offer_key
        ]
        if not listings:
            raise HTTPException(404, "指定 offer 已下架")
        if allowed_sids is not None and str(listings[0]["sid"]) not in allowed_sids:
            raise HTTPException(403, "无权查看该 offer")

        target_asin = str(listings[0]["asin"])
        offer_key = [(target_sid, target_asin, target_seller_sku)]
        sales_map = fetch_sales_windows(conn, offer_key)
        ad_set = fetch_ad_on_asins(conn, offer_key)
        main = _enrich_row(listings[0], sales_map, ad_set)
        launch = _offer_launch_info(conn, main)
        _apply_offer_launch(main, launch)
        from .profit_evidence import fetch_profit_evidence
        main['profit_evidence'] = fetch_profit_evidence(conn, target_sid, target_asin, target_seller_sku)
        from .product_overview import fetch_product_overview
        main["overview"] = fetch_product_overview(
            conn,
            sid=target_sid,
            asin=target_asin,
            seller_sku=target_seller_sku,
            shop_name=str(main.get("shop_name") or ""),
        )

        
        
        shipping_sku = str(main.get("local_sku") or target_seller_sku or "")
        plan_year = date.today().year
        main["plan_year"] = plan_year
        shipping_rows = fetch_shipping_for_listing_sku(
            conn,
            sid=target_sid,
            seller_sku=target_seller_sku,
            local_sku=str(main.get("local_sku") or ""),
            asin=target_asin,
            year=plan_year,
        )
        from .shipping_evidence import attach_amazon_shipping, latest_pending_stages
        attach_amazon_shipping(conn, target_sid, shipping_rows)
        main["pending_shipping_stages"] = latest_pending_stages(shipping_rows)
        main["shipping"] = shipping_rows
        from .submitted_shipping import attach_submitted_shipping
        submitted_row = dict(sid=target_sid, localSku=str(main.get('local_sku') or ''))
        attach_submitted_shipping(conn, [submitted_row])
        main['submitted_shipping_plans'] = submitted_row['submittedShippingPlans']
        main["shipping_scope"] = {
            "kind": "shop_local_sku",
            "sid": target_sid,
            "asin": target_asin,
            "seller_sku": target_seller_sku,
            "shipping_sku": shipping_sku,
            "source_has_native_asin": False,
            "source_has_native_offer_identity": False,
            "source_has_sign_date": False,
            "offer_attribution": False,
            "matched_by": "shop+listing_sku",
        }

        
        main["purchase_plans"] = fetch_purchase_plans_for_local_sku(
            conn, local_sku=str(main.get("local_sku") or ""), year=plan_year
        )
        main["purchase_scope"] = {
            "kind": "local_sku",
            "local_sku": str(main.get("local_sku") or ""),
            "offer_attribution": False,
            "matched_by": "local_sku",
            "window": "current_year",
        }

        from .purchase_evidence import fetch_purchase_evidence
        main["purchase_evidence"] = fetch_purchase_evidence(
            conn, local_sku=str(main.get("local_sku") or ""),
            sid=target_sid, plans=main["purchase_plans"],
        )

        from mwkj2_api.inventory_router import _resolve_restock_operator_scope
        from .jingpu_detail import fetch_precision_row, apply_precision_detail
        precision = fetch_precision_row(
            conn, sid=target_sid, asin=target_asin, sku=target_seller_sku,
            owners=_resolve_restock_operator_scope(current_user, db),
        )
        apply_precision_detail(main, precision)
        return main






YOY_SHIFT_DAYS = 364


@router.get("/detail/{asin}/daily-sales")
def detail_daily_sales(
    asin: str,
    sid: str = Query(...),
    seller_sku: str = Query(...),
    days: int = Query(90, ge=7, le=180),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    requested_asin = str(asin or "").strip().upper()
    target_sid = str(sid or "").strip()
    target_sku = str(seller_sku or "").strip()
    if not requested_asin or not target_sid or not target_sku:
        raise HTTPException(400, "asin、sid 和 seller_sku 必须是非空值")

    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")

        params: Dict[str, Any] = {
            "sid": target_sid,
            "asin": requested_asin,
            "sku": target_sku,
            "days": days,
            "yoy_from": YOY_SHIFT_DAYS + days - 1,
            "yoy_to": YOY_SHIFT_DAYS,
        }
        
        
        sales_rows = conn.execute(text("""
            SELECT DATE(order_time) AS d, SUM(CAST(Sales AS SIGNED)) AS units
            FROM sale_all
            WHERE sid = :sid AND ASIN = :asin AND MSKU = :sku
              AND (
                order_time >= DATE_SUB(CURDATE(), INTERVAL :days DAY)
                OR (order_time >= DATE_SUB(CURDATE(), INTERVAL :yoy_from DAY)
                    AND order_time <= DATE_SUB(CURDATE(), INTERVAL :yoy_to DAY))
              )
            GROUP BY DATE(order_time)
        """), params).all()
        
        
        
        fba_rows = conn.execute(text("""
            SELECT latest.d,
                   SUM(CAST(fh.fba_available AS UNSIGNED)) AS fba
            FROM fba_history fh
            JOIN (
                SELECT DATE(time) AS d, MAX(time) AS snapshot_time
                FROM fba_history
                WHERE sid = :sid AND asin = :asin AND msku = :sku
                  AND time >= DATE_SUB(CURDATE(), INTERVAL :days DAY)
                GROUP BY DATE(time)
            ) latest
              ON DATE(fh.time) = latest.d
             AND fh.time = latest.snapshot_time
            WHERE fh.sid = :sid AND fh.asin = :asin AND fh.msku = :sku
            GROUP BY latest.d
        """), params).all()

    sales_map = {r[0]: float(r[1] or 0) for r in sales_rows}
    fba_map = {r[0]: int(r[1] or 0) for r in fba_rows}
    today = date.today()
    window_dates = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    yoy_dates = [d - timedelta(days=YOY_SHIFT_DAYS) for d in window_dates]

    series = []
    for d in window_dates:
        series.append({
            "date": d.isoformat(),
            "units": sales_map.get(d, 0.0),
            "fba": fba_map.get(d),  
        })

    
    
    has_yoy = any(d in sales_map for d in yoy_dates)
    last_year = None
    if has_yoy:
        last_year = [
            {"date": d.isoformat(), "units": sales_map.get(d, 0.0)}
            for d in yoy_dates
        ]

    return {
        "asin": requested_asin,
        "sid": target_sid,
        "sellerSku": target_sku,
        "days": days,
        "series": series,
        "lastYear": last_year,
        "lastYearShiftDays": YOY_SHIFT_DAYS,
    }




def _lingxing_campaign_state(row: Dict[str, Any]) -> str:
    return str(
        row.get("state")
        or row.get("campaign_state")
        or row.get("campaignState")
        or row.get("status")
        or row.get("serving_status")
        or ""
    ).strip()


def _ad_state_key(value: Any) -> str:
    state = str(value or "").strip().casefold()
    for key, tokens in (
        ("archived", ("archive", "归档")),
        ("paused", ("pause", "暂停")),
        ("enabled", ("enable", "启用")),
        ("deleted", ("delete", "删除")),
        ("disabled", ("disable", "停用")),
        ("ended", ("ended", "结束")),
    ):
        if any(token in state for token in tokens):
            return key
    return state


def _verify_lingxing_campaigns(
    *, sid: str, profile_id: str, campaigns: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """按本地已知 campaign_id 核对领星状态；不按活动名猜产品归属。"""
    campaign_ids = [
        str(item.get("campaignId") or "").strip()
        for item in campaigns
        if str(item.get("campaignId") or "").strip()
    ]
    checked_at = datetime.now().isoformat(timespec="seconds")
    if not campaign_ids:
        return {
            "status": "not_applicable",
            "checkedAt": checked_at,
            "detail": "本地来源没有可用于精确核验的活动 ID，未按活动名称猜测归属。",
            "campaignStates": {},
        }
    if not profile_id:
        return {
            "status": "unavailable",
            "checkedAt": checked_at,
            "detail": "该店铺没有可用的领星广告 profile，保留本地快照状态。",
            "campaignStates": {},
        }

    cache_key = ("lingxing", str(sid), str(profile_id), tuple(sorted(set(campaign_ids))))
    cached = _ad_verify_cache_get(cache_key)
    if cached is not None:
        return cached

    
    from mwkj2_api.ads_overview_router import _fetch_lingxing_sp_campaign_state_map

    live_rows = _fetch_lingxing_sp_campaign_state_map(sid, profile_id, campaign_ids)
    states: Dict[str, Dict[str, Any]] = {}
    for campaign_id, row in live_rows.items():
        budget = row.get("daily_budget") or row.get("dailyBudget")
        try:
            daily_budget = float(budget) if budget not in (None, "") else None
        except (TypeError, ValueError):
            daily_budget = None
        states[str(campaign_id)] = {
            "state": _lingxing_campaign_state(row),
            "servingStatus": str(row.get("serving_status") or "").strip(),
            "dailyBudget": daily_budget,
        }

    matched = len(states)
    if matched:
        status = "matched" if matched == len(set(campaign_ids)) else "partial"
        detail = f"已按活动 ID 核对 {matched}/{len(set(campaign_ids))} 个活动的当前状态。"
    else:
        status = "unavailable"
        detail = "领星接口未返回可核对状态；这不表示活动不存在，已保留本地快照。"
    result = {
        "status": status,
        "checkedAt": checked_at,
        "detail": detail,
        "campaignStates": states,
    }
    _ad_verify_cache_set(cache_key, result)
    return result


def _verify_amazon_ads_offer(
    *, auth: Dict[str, Any], asin: str, seller_sku: str,
) -> Dict[str, Any]:
    """用 Ads API 按 ASIN + Seller SKU 反查 Product Ad 与 campaign。"""
    profile_id = str(auth.get("ads_profile_id") or "").strip()
    cache_key = (
        "amazon_ads", profile_id, str(asin or "").strip().upper(),
        str(seller_sku or "").strip().casefold(),
    )
    cached = _ad_verify_cache_get(cache_key)
    if cached is not None:
        return cached
    result = fetch_amazon_ads_offer_campaigns(
        auth,
        asin=asin,
        seller_sku=seller_sku,
    )
    _ad_verify_cache_set(cache_key, result)
    return result


def _verify_sp_api_offer(
    *, auth: Optional[Dict[str, Any]], asin: str, seller_sku: str,
) -> Dict[str, Any]:
    """用 Amazon Listings Items API 核验 SKU/ASIN；不把它描述成广告数据源。"""
    checked_at = datetime.now().isoformat(timespec="seconds")
    if not auth or not all(
        str(auth.get(key) or "").strip()
        for key in ("seller_id", "refresh_token", "marketplace_id")
    ):
        return {
            "status": "unavailable",
            "checkedAt": checked_at,
            "detail": "该店铺没有可用的 Amazon SP-API 授权。",
            "asin": None,
            "asinMatch": None,
        }

    cache_key = (
        "sp_api", str(auth.get("seller_id") or ""),
        str(auth.get("marketplace_id") or ""), seller_sku, asin,
    )
    cached = _ad_verify_cache_get(cache_key)
    if cached is not None:
        return cached

    from listing.services import sp_api_client as spa

    try:
        payload = spa.get_listings_item(
            refresh_token=str(auth.get("refresh_token") or ""),
            seller_id=str(auth.get("seller_id") or ""),
            sku=seller_sku,
            marketplace_id=str(auth.get("marketplace_id") or ""),
            region=str(auth.get("region") or "") or None,
            included_data="summaries,issues",
        )
        summaries = payload.get("summaries") if isinstance(payload, dict) else []
        summaries = summaries if isinstance(summaries, list) else []
        remote_asin = next(
            (
                str(item.get("asin") or "").strip().upper()
                for item in summaries
                if isinstance(item, dict) and item.get("asin")
            ),
            "",
        )
        issues = payload.get("issues") if isinstance(payload, dict) else []
        issue_count = len(issues) if isinstance(issues, list) else 0
        asin_match = remote_asin == asin if remote_asin else None
        if asin_match is False:
            status = "mismatch"
            detail = f"Seller SKU 在线，但 Amazon 返回 ASIN {remote_asin}，与当前产品不一致。"
        elif asin_match is True:
            status = "verified"
            detail = f"Amazon 已确认该 Seller SKU 对应当前 ASIN；问题项 {issue_count} 条。"
        else:
            status = "verified"
            detail = f"Amazon 已找到该 Seller SKU，但本次响应未带 ASIN；问题项 {issue_count} 条。"
        result = {
            "status": status,
            "checkedAt": checked_at,
            "detail": detail,
            "asin": remote_asin or None,
            "asinMatch": asin_match,
            "issueCount": issue_count,
        }
    except spa.SpApiError as exc:
        if exc.status_code == 404:
            result = {
                "status": "not_found",
                "checkedAt": checked_at,
                "detail": "Amazon 未找到该店铺下的 Seller SKU；请先核对产品身份。",
                "asin": None,
                "asinMatch": None,
            }
        else:
            result = {
                "status": "unavailable",
                "checkedAt": checked_at,
                "detail": "Amazon SP-API 本次核验失败；不影响已入库广告业绩的展示。",
                "asin": None,
                "asinMatch": None,
            }
    except Exception:
        result = {
            "status": "unavailable",
            "checkedAt": checked_at,
            "detail": "Amazon SP-API 本次核验失败；不影响已入库广告业绩的展示。",
            "asin": None,
            "asinMatch": None,
        }
    _ad_verify_cache_set(cache_key, result)
    return result


def _sp_text_values(attributes: Any, key: str, limit: int = 20) -> List[str]:
    """Extract text attributes from a Listings Items response without mutating it."""
    if not isinstance(attributes, dict):
        return []
    values = []
    for item in attributes.get(key) or []:
        value = item.get("value") if isinstance(item, dict) else item
        text_value = str(value or "").strip()
        if text_value:
            values.append(text_value)
        if len(values) >= limit:
            break
    return values


def _verify_sp_api_listing_copy(
    *, auth: Optional[Dict[str, Any]], asin: str, seller_sku: str,
) -> Dict[str, Any]:
    """Read the current Amazon copy for one exact offer; never write listing tables."""
    checked_at = datetime.now().isoformat(timespec="seconds")
    if not auth or not all(
        str(auth.get(key) or "").strip()
        for key in ("seller_id", "refresh_token", "marketplace_id")
    ):
        return {
            "status": "unavailable", "checkedAt": checked_at,
            "detail": "该店铺没有可用的 Amazon SP-API 授权。", "copy": None,
        }

    cache_key = (
        "sp_listing_copy", str(auth.get("seller_id") or ""),
        str(auth.get("marketplace_id") or ""), seller_sku, asin,
    )
    cached = _ad_verify_cache_get(cache_key)
    if cached is not None:
        return cached

    from listing.services import sp_api_client as spa

    try:
        payload = spa.get_listings_item(
            refresh_token=str(auth.get("refresh_token") or ""),
            seller_id=str(auth.get("seller_id") or ""),
            sku=seller_sku,
            marketplace_id=str(auth.get("marketplace_id") or ""),
            region=str(auth.get("region") or "") or None,
            included_data="summaries,issues,attributes",
        )
        summaries = payload.get("summaries") if isinstance(payload, dict) else []
        summaries = summaries if isinstance(summaries, list) else []
        remote_asin = next((
            str(item.get("asin") or "").strip().upper()
            for item in summaries if isinstance(item, dict) and item.get("asin")
        ), "")
        if remote_asin and remote_asin != asin:
            result = {
                "status": "mismatch", "checkedAt": checked_at,
                "detail": f"Amazon 返回 ASIN {remote_asin}，与当前产品不一致。",
                "copy": None,
            }
        else:
            attributes = payload.get("attributes") if isinstance(payload, dict) else {}
            title_values = _sp_text_values(attributes, "item_name", 1)
            summary_title = next((
                str(item.get("itemName") or "").strip()
                for item in summaries if isinstance(item, dict) and item.get("itemName")
            ), "")
            bullets = _sp_text_values(attributes, "bullet_point", 10)
            descriptions = _sp_text_values(attributes, "product_description", 1)
            search_terms = _sp_text_values(attributes, "generic_keyword", 20)
            copy = {
                "title": summary_title or (title_values[0] if title_values else ""),
                "itemHighlights": [],
                "bullets": bullets,
                "description": descriptions[0] if descriptions else "",
                "searchTerms": " ".join(search_terms),
            }
            has_copy = any((copy["title"], bullets, copy["description"], copy["searchTerms"]))
            result = {
                "status": "verified" if has_copy else "empty",
                "checkedAt": checked_at,
                "detail": (
                    "Amazon Listings Items API 已返回当前在线文案。"
                    if has_copy else "Amazon 已找到该 Seller SKU，但本次响应未返回可展示文案。"
                ),
                "copy": copy if has_copy else None,
            }
    except spa.SpApiError as exc:
        result = {
            "status": "not_found" if exc.status_code == 404 else "unavailable",
            "checkedAt": checked_at,
            "detail": (
                "Amazon 未找到该店铺下的 Seller SKU。"
                if exc.status_code == 404 else "Amazon 在线文案本次读取失败。"
            ),
            "copy": None,
        }
    except Exception:
        result = {
            "status": "unavailable", "checkedAt": checked_at,
            "detail": "Amazon 在线文案本次读取失败。", "copy": None,
        }
    _ad_verify_cache_set(cache_key, result)
    return result

@router.get("/detail/{asin}/ads")
def detail_ads(
    asin: str,
    sid: str = Query(...),
    seller_sku: str = Query(...),
    days: int = Query(90, ge=7, le=365),
    verify_live: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """单 offer 广告证据：日报业绩 + 活动快照 + 可选外部在线核验。

    - `sp_report_daily`：唯一用于历史业绩与 7/30 天汇总；同日先聚合。
    - `sp_report`：只取最新活动状态/预算，不累加互相重叠的报表窗口。
    - `verify_live=true`：运营主动触发领星活动状态与 Amazon Listing 在线核验。

    Amazon SP-API 不提供广告报表，只用于核验 Seller SKU/ASIN 身份；门户不在页面请求中
    执行广告同步或写动作。ACOS/CPC 按期间总量重算，不取逐日平均。
    """
    requested_asin = str(asin or "").strip().upper()
    target_sid = str(sid or "").strip()
    target_sku = str(seller_sku or "").strip()
    if not requested_asin or not target_sid or not target_sku:
        raise HTTPException(400, "asin、sid 和 seller_sku 必须是非空值")
    verify_requested = verify_live if isinstance(verify_live, bool) else False

    eng = _get_engine()
    sp_auth: Optional[Dict[str, Any]] = None
    ads_auth: Dict[str, Any] = {}
    ads_profile_id = ""
    currency = ""
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")

        shop_row = conn.execute(
            text(
                """
                SELECT id, Shop_Name, Currency, marketplace_id
                FROM amz_shop_list
                WHERE sid = :sid
                LIMIT 1
                """
            ),
            {"sid": target_sid},
        ).mappings().first()
        shop_name = str(shop_row["Shop_Name"] or "") if shop_row else ""
        currency = str(shop_row["Currency"] or "") if shop_row else ""
        if not shop_name:
            
            return {
                "asin": requested_asin, "sid": target_sid, "sellerSku": target_sku,
                "days": days, "shopName": "", "series": [],
                "windows": {}, "available": False, "metricsAvailable": False,
                "evidenceAvailable": False, "dataStatus": "unavailable",
                "campaigns": [],
                "liveVerificationRequested": verify_requested,
                "offerAttribution": False,
                "sources": [{
                    "key": "identity", "label": "店铺身份解析", "status": "unavailable",
                    "detail": "未能由 SID 解析出店铺名，未查询或猜测其它店铺。",
                }],
                "note": "未能由 SID 解析出店铺名，无法查询广告表",
            }

        freshness = fetch_ad_source_freshness(conn, shop_name=shop_name)
        series = fetch_ad_daily_for_offer(
            conn,
            shop_name=shop_name,
            seller_sku=target_sku,
            asin=requested_asin,
            days=days,
            end_date=freshness.get("dailyDataCutoff"),
        )
        campaigns = fetch_ad_snapshot_campaigns_for_offer(
            conn,
            shop_name=shop_name,
            seller_sku=target_sku,
            asin=requested_asin,
        )

        if verify_requested:
            auth_row = conn.execute(
                text(
                    """
                    SELECT sp.seller_id, sp.refresh_token, sp.marketplace_id, sp.region,
                           ads.ads_profile_id, ads.ads_refresh_token,
                           ads.region AS ads_region,
                           ads.marketplace_id AS ads_marketplace_id
                    FROM amz_shop_list s
                    LEFT JOIN sp_shop_auth sp
                      ON sp.name = s.Shop_Name
                     AND sp.marketplace_id = s.marketplace_id
                     AND sp.is_active = 1
                    LEFT JOIN ads_shop_auth ads
                      ON ads.name = s.Shop_Name
                     AND ads.marketplace_id = s.marketplace_id
                     AND ads.is_active = 1
                    WHERE s.sid = :sid
                    ORDER BY sp.id DESC, ads.id DESC
                    LIMIT 1
                    """
                ),
                {"sid": target_sid},
            ).mappings().first()
            if auth_row:
                sp_auth = dict(auth_row)
                ads_profile_id = str(auth_row["ads_profile_id"] or "").strip()
                ads_auth = {
                    "ads_profile_id": ads_profile_id,
                    "ads_refresh_token": auth_row["ads_refresh_token"],
                    "ads_region": auth_row["ads_region"],
                    "marketplace_id": auth_row["ads_marketplace_id"],
                }

    def _window(n: int) -> Dict[str, Any]:
        
        try:
            window_end = date.fromisoformat(
                str(freshness.get("dailyDataCutoff") or "")[:10]
            )
        except ValueError:
            window_end = date.today()
        cutoff = (window_end - timedelta(days=n - 1)).isoformat()
        end_day = window_end.isoformat()
        rows = [r for r in series if cutoff <= r["date"] <= end_day]
        cost = sum(r["cost"] for r in rows)
        sales = sum(r["sales"] for r in rows)
        clicks = sum(r["clicks"] for r in rows)
        orders = sum(r["orders"] for r in rows)
        return {
            "days": n,
            "activeDays": len(rows),
            "impressions": sum(r["impressions"] for r in rows),
            "clicks": clicks,
            "orders": orders,
            "units": sum(r["units"] for r in rows),
            "cost": round(cost, 2),
            "sales": round(sales, 2),
            
            "acos": round(cost / sales, 4) if sales > 0 else None,
            "cpc": round(cost / clicks, 4) if clicks > 0 else None,
            "cpa": round(cost / orders, 4) if orders > 0 else None,
        }

    lingxing = {
        "status": "not_checked",
        "checkedAt": None,
        "detail": "按需用已知活动 ID 核对当前状态；不会按活动名称猜测产品归属。",
        "campaignStates": {},
    }
    amazon_ads = {
        "status": "not_checked",
        "checkedAt": None,
        "detail": "按需用 ASIN + Seller SKU 在线反查商品广告与活动。",
        "campaigns": [],
    }
    sp_api = {
        "status": "not_checked",
        "checkedAt": None,
        "detail": "可核验 Seller SKU 与 ASIN 是否在线；SP-API 不提供广告花费或 ACOS。",
        "asin": None,
        "asinMatch": None,
    }
    snapshot_last = max(
        [str(item.get("stateAt") or "") for item in campaigns] or [""]
    ) or None
    local_campaign_count = len(campaigns)
    if verify_requested:
        amazon_ads = _verify_amazon_ads_offer(
            auth=ads_auth,
            asin=requested_asin,
            seller_sku=target_sku,
        )
        campaigns_by_id = {
            str(item.get("campaignId") or "").strip(): item
            for item in campaigns
            if str(item.get("campaignId") or "").strip()
        }
        for live_campaign in amazon_ads.get("campaigns") or []:
            campaign_id = str(live_campaign.get("campaignId") or "").strip()
            if not campaign_id:
                continue
            current = campaigns_by_id.get(campaign_id)
            if current is None:
                campaigns.append(live_campaign)
                campaigns_by_id[campaign_id] = live_campaign
                continue
            previous_state = current.get("state") or ""
            for field in (
                "adGroupId", "adId", "name", "state", "stateLevel", "adState",
                "dailyBudget", "stateSource", "stateAt", "productStateAt",
            ):
                incoming = live_campaign.get(field)
                if incoming not in (None, ""):
                    current[field] = incoming
            current["previousState"] = previous_state or None
            current["verifiedAt"] = amazon_ads.get("checkedAt")

        lingxing = _verify_lingxing_campaigns(
            sid=target_sid,
            profile_id=ads_profile_id,
            campaigns=campaigns,
        )
        sp_api = _verify_sp_api_offer(
            auth=sp_auth,
            asin=requested_asin,
            seller_sku=target_sku,
        )

        for campaign in campaigns:
            live = lingxing["campaignStates"].get(campaign["campaignId"])
            if not live:
                continue
            previous_state = campaign.get("state") or ""
            live_state = live.get("state") or live.get("servingStatus") or ""
            if live_state:
                campaign["state"] = live_state
            if live.get("dailyBudget") is not None:
                campaign["dailyBudget"] = live["dailyBudget"]
            campaign["stateSource"] = "lingxing_api"
            campaign["stateLevel"] = "campaign"
            
            campaign["verifiedAt"] = lingxing.get("checkedAt")
            campaign["previousState"] = previous_state or None
            campaign["stateConflict"] = bool(
                previous_state and live_state
                and _ad_state_key(previous_state) != _ad_state_key(live_state)
            )

    daily_last = series[-1]["date"] if series else None
    daily_cutoff = freshness.get("dailyDataCutoff")
    snapshot_cutoff = freshness.get("snapshotSyncedAt")
    sources = [
        {
            "key": "sp_report_daily",
            "label": "广告业绩日报",
            "status": "matched" if series else "no_match",
            "asOf": daily_last,
            "dataCutoff": daily_cutoff,
            "syncedAt": freshness.get("dailySyncedAt"),
            "detail": (
                f"当前 offer 匹配 {len(series)} 个投放日；店铺日报更新至 {daily_cutoff or '未知'}。"
                if series else
                f"截至店铺日报 {daily_cutoff or '未知'}，当前 offer 在近 {days} 天未匹配到业绩行。"
            ),
        },
        {
            "key": "sp_report",
            "label": "广告活动快照",
            "status": "matched" if local_campaign_count else "no_match",
            "asOf": snapshot_last,
            "dataCutoff": snapshot_cutoff,
            "detail": (
                f"精确匹配 {local_campaign_count} 个活动关联；只读取最新状态和预算，不累加重叠报表。"
                if local_campaign_count else
                f"截至店铺快照 {snapshot_cutoff or '未知'}，未匹配到当前 offer 的活动。"
            ),
        },
        {
            "key": "amazon_ads_api",
            "label": "Amazon Ads API",
            "status": amazon_ads.get("status"),
            "asOf": amazon_ads.get("checkedAt"),
            "detail": amazon_ads.get("detail"),
        },
        {
            "key": "lingxing_api",
            "label": "领星广告 API",
            "status": lingxing.get("status"),
            "asOf": lingxing.get("checkedAt"),
            "detail": lingxing.get("detail"),
        },
        {
            "key": "amazon_sp_api",
            "label": "Amazon SP-API 商品核验",
            "status": sp_api.get("status"),
            "asOf": sp_api.get("checkedAt"),
            "detail": sp_api.get("detail"),
        },
    ]
    metrics_available = bool(series)
    evidence_available = metrics_available or bool(campaigns)
    if metrics_available:
        data_status = "metrics"
        note = "广告业绩来自逐日表；当前活动状态以来源标注的最新证据为准。"
    elif campaigns:
        data_status = "campaigns_only"
        note = f"已找到广告活动，但近 {days} 天没有可归属到当前 offer 的逐日业绩。"
    else:
        data_status = "no_match"
        note = (
            "两个本地广告来源均未匹配当前 offer；可按需核对外部接口，"
            "不能仅据此断言该商品从未投放。"
        )

    return {
        "asin": requested_asin,
        "sid": target_sid,
        "sellerSku": target_sku,
        "shopName": shop_name,
        "currency": currency,
        "days": days,
        "series": series,
        "windows": {"d7": _window(7), "d30": _window(30)},
        "available": metrics_available,
        "metricsAvailable": metrics_available,
        "evidenceAvailable": evidence_available,
        "dataStatus": data_status,
        "campaigns": campaigns,
        "sources": sources,
        "liveVerificationRequested": verify_requested,
        "source": "sp_report_daily + sp_report + 按需 Amazon Ads API / 领星 API / Amazon SP-API",
        "offerAttribution": True,
        "note": note,
    }




@router.post("/precision-feedback")
def submit_precision_feedback(body: dict = Body(...),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db)):
    from .precision_feedback import save_feedback
    from .jingpu_queue import fetch_jingpu_candidates
    from mwkj2_api.inventory_router import _resolve_restock_operator_scope
    values = [body.get(k) for k in ('sid', 'asin', 'sellerSku', 'note')]
    if any(not isinstance(v, str) or not v.strip() for v in values):
        raise HTTPException(422, "请提供店铺、ASIN、Seller SKU 和反馈内容")
    sid, asin, sku, note = [v.strip() for v in values]
    evidence_text = str(body.get('evidenceText') or '').strip()
    if any(len(v) > limit for v, limit in zip((sid, asin, sku, note), (32, 16, 128, 200))):
        raise HTTPException(422, "商品身份超长或反馈超过200字")
    try:
        with _get_engine().begin() as conn:
            allowed = _resolve_user_sid_filter(current_user, db, conn, None)
            if allowed is not None and sid not in {str(v) for v in allowed}:
                raise HTTPException(403, "无权访问该店铺")
            rows = fetch_jingpu_candidates(conn, sid_filter=[sid],
                allowed_operator_names=_resolve_restock_operator_scope(current_user, db), search=sku)
            rows = [r for r in rows if r['asin'] == asin and r['sku'] == sku]
            if len(rows) != 1:
                raise HTTPException(404, "未找到有权反馈的唯一在售精铺商品，请刷新后重试")
            log_id = save_feedback(conn, rows[0], note,
                current_user.full_name or current_user.username, evidence_text)
        return {"id": log_id, "saved": True}
    except SQLAlchemyError as exc:
        raise HTTPException(503, "反馈保存失败，请稍后核对记录再重试") from exc


def _target_days_offer(conn, body, current_user, db, *, locking=False):
    from mwkj2_api.inventory_router import _resolve_restock_operator_scope
    allowed = _resolve_user_sid_filter(current_user, db, conn, None)
    if allowed is not None and body.sid not in {str(v) for v in allowed}:
        raise HTTPException(403, '无权访问该店铺的备货天数')
    shop = conn.execute(text('''SELECT Shop_Name, Merchandising FROM amz_shop_list
        WHERE sid=:sid'''), dict(sid=body.sid)).mappings().first()
    names = _resolve_restock_operator_scope(current_user, db)
    operator = str(shop['Merchandising'] or '').replace('\r', '').replace('\n', '').strip() if shop else ''
    if not shop or (names is not None and operator not in names):
        raise HTTPException(403, '商品不在当前运营权限范围内')
    suffix = ' FOR UPDATE NOWAIT' if locking and conn.dialect.name == 'mysql' else ''
    links = conn.execute(text('''SELECT sid, asin, seller_sku, local_sku FROM listing
        WHERE sid=:sid AND asin=:asin AND seller_sku=:sku AND local_sku=:local
          AND is_delete='0' ''' + suffix), dict(sid=body.sid, asin=body.asin,
            sku=body.sellerSku, local=body.localSku)).mappings().all()
    if len(links) != 1:
        raise HTTPException(409, '商品链接已变化或不唯一，请刷新后重新核对')
    from .target_days import setting_key
    link = links[0]
    canonical = dict(sid=str(link['sid']), asin=link['asin'],
        sellerSku=link['seller_sku'], localSku=link['local_sku'])
    if setting_key(canonical) != setting_key(body.model_dump()):
        raise HTTPException(409, '商品链接身份与请求不一致，请刷新后重新核对')


@router.get('/restock-days')
def get_restock_days(sid: str, asin: str, sellerSku: str, localSku: str,
    current_user: User = Depends(require_any_menu('amz_restock_workbench', 'amz')),
    db: Session = Depends(get_db)):
    from . import target_days
    from pydantic import ValidationError
    try:
        body = DaysIdentity(sid=sid, asin=asin, sellerSku=sellerSku, localSku=localSku)
        with _get_engine().connect() as conn:
            _target_days_offer(conn, body, current_user, db)
            return target_days.read(conn, body.model_dump(), history=True)
    except ValidationError as exc:
        raise HTTPException(422, '商品身份格式无效') from exc
    except (SQLAlchemyError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, '备货天数读取失败，请稍后重试') from exc


@router.patch('/restock-days')
def save_restock_days(body: DaysWrite,
    current_user: User = Depends(require_any_menu('amz_restock_workbench', 'amz')),
    db: Session = Depends(get_db)):
    from . import target_days
    try:
        with _get_engine().begin() as conn:
            _target_days_offer(conn, body, current_user, db, locking=True)
            return target_days.append(conn, body.model_dump(), body.days, body.revision,
                current_user.full_name or current_user.username)
    except (SQLAlchemyError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, '保存结果未确认，请重新打开查看记录后再决定是否重试') from exc


@router.post("/operator-market-keywords")
def submit_operator_market_keywords(
    body: dict = Body(...),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    sid = body.get("sid")
    if not isinstance(sid, str) or not sid.strip() or len(sid) > 32:
        raise HTTPException(422, "缺少有效店铺 SID")
    sid = sid.strip()
    words = normalize_keywords(body.get("keywords"))
    try:
        with _get_engine().begin() as conn:
            allowed = _resolve_user_sid_filter(current_user, db, conn, None)
            if allowed is not None and sid not in {str(v) for v in allowed}:
                raise HTTPException(403, "无权为该店铺提交关键词")
            return save_keywords(conn, sid, words)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "关键词保存失败，请稍后重试；重复提交不会重置 RPA 状态") from exc


@router.get("/personal-tags")
def personal_tag_names(
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    from .personal_tags import PersonalProductTag, own_tags_query
    try:
        names = own_tags_query(db, current_user.id).with_entities(
            PersonalProductTag.tag_name).distinct().order_by(PersonalProductTag.tag_name).all()
        return {"tags": [row[0] for row in names]}
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "个人标签暂不可用，请确认标签表迁移已完成") from exc


def _personal_tag_offer(current_user, db, sid, asin, seller_sku):
    from .personal_tags import offer_key
    key = offer_key(sid, asin, seller_sku)
    if not all(key) or any(len(v) > limit for v, limit in zip(key, (32, 16, 128))):
        raise HTTPException(422, "请提供完整的店铺、ASIN 和 Seller SKU")
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and key[0] not in {str(v) for v in allowed}:
            raise HTTPException(403, "无权访问该店铺")
        _resolve_listing_evidence_offer(conn, key[1], key[0], key[2], "")
    return key


@router.get("/detail/{asin}/personal-tags")
def read_personal_tags(
    asin: str, sid: str, seller_sku: str,
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    from .personal_tags import offer_tags_query
    key = _personal_tag_offer(current_user, db, sid, asin, seller_sku)
    try:
        return {"tags": sorted(row.tag_name for row in offer_tags_query(db, current_user.id, key))}
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "个人标签读取失败，请稍后重试") from exc


@router.put("/detail/{asin}/personal-tags")
def write_personal_tags(
    asin: str, sid: str, seller_sku: str, body: dict = Body(...),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    from .personal_tags import normalize_tags, replace_offer_tags
    names = normalize_tags(body.get("tags"))
    key = _personal_tag_offer(current_user, db, sid, asin, seller_sku)
    try:
        return {"tags": replace_offer_tags(db, current_user.id, key, names)}
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "个人标签保存失败，请重试") from exc

@router.get("/detail/{asin}/keywords")
def detail_keywords(
    asin: str,
    sid: str = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """按当前店铺站点读取 Sorftime 市场词，保留采集时间及月度指标口径。"""
    requested_asin = str(asin or "").strip().upper()
    target_sid = str(sid or "").strip()
    if not requested_asin or not target_sid:
        raise HTTPException(400, "asin 和 sid 必须是非空值")

    with _get_engine().connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")
        return load_keywords(conn, requested_asin, sid=target_sid)


def _to_int_or_none(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _small_category(raw):
    import ast
    try:
        value = raw if isinstance(raw, dict) else ast.literal_eval(str(raw or '{}'))
        if isinstance(value, dict):
            return {'name': str(value.get('category') or ''), 'rank': _to_int_or_none(value.get('rank'))}
    except (ValueError, SyntaxError, TypeError):
        pass
    return {'name': '', 'rank': None}


def _resolve_listing_evidence_offer(conn, asin, sid, seller_sku, local_sku):
    """Call only after store ACL; never trust a client-supplied local SKU association."""
    rows = conn.execute(text("""
        SELECT l.sid, l.asin, l.seller_sku, l.local_sku, l.item_name,
               l.listing_price, l.currency_code, l.review_num, l.last_star,
               l.synced_at, l.seller_category, l.seller_rank, l.small_rank,
               s.Shop_Name AS shop_name
        FROM listing l LEFT JOIN amz_shop_list s ON s.sid = l.sid
        WHERE l.sid = :sid AND UPPER(TRIM(l.asin)) = :asin
          AND LOWER(TRIM(l.seller_sku)) = :sku
          AND l.status = '1' AND l.is_delete = '0'
        LIMIT 2
    """), {"sid": sid, "asin": asin, "sku": seller_sku.casefold()}).mappings().all()
    if not rows:
        raise HTTPException(404, "未找到当前在售 offer")
    if len(rows) != 1:
        raise HTTPException(409, "当前 offer 存在重复身份，请先核实商品映射")
    offer = dict(rows[0])
    if normalize_offer_key(offer["sid"], offer["asin"], offer["seller_sku"]) != normalize_offer_key(sid, asin, seller_sku):
        raise HTTPException(404, "未找到指定 offer")
    if local_sku and str(local_sku).strip().casefold() != str(offer.get("local_sku") or "").strip().casefold():
        raise HTTPException(409, "本地 SKU 与当前 offer 映射不一致，请刷新产品后重试")
    return offer


@router.get("/detail/{asin}/arrival-compensation", response_model=ArrivalCompensationReport)
def detail_arrival_compensation(
    asin: str, sid: str = Query(..., min_length=1, max_length=32),
    seller_sku: str = Query(..., min_length=1, max_length=128),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    """Read authorized cached receipt annotations without changing stock or plans."""
    sid, asin, seller_sku = sid.strip(), asin.strip().upper(), seller_sku.strip()
    if not all((sid, asin, seller_sku)):
        raise HTTPException(400, "商品身份不完整")
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and sid not in {str(value) for value in allowed}:
            raise HTTPException(403, "无权访问该店铺")
        offer = _resolve_listing_evidence_offer(conn, asin, sid, seller_sku, "")
        shops = conn.execute(text("""SELECT Merchandising FROM amz_shop_list
            WHERE sid=:sid LIMIT 2"""), {"sid": str(offer["sid"])}).mappings().all()
        operator = shops[0]["Merchandising"] if len(shops) == 1 else None
        return arrival_compensation(conn, db, current_user, offer, operator)


@router.get("/detail/{asin}/queue-facts")
def detail_queue_facts(
    asin: str, sid: str = Query(...), seller_sku: str = Query(...),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    """Selected product only; external reads never block the main queue."""
    sid, asin, seller_sku = str(sid).strip(), asin.strip().upper(), seller_sku.strip()
    if not all((sid, asin, seller_sku)):
        raise HTTPException(400, "商品身份不完整")
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and sid not in {str(value) for value in allowed}:
            raise HTTPException(403, "无权访问该店铺")
        offer = _resolve_listing_evidence_offer(conn, asin, sid, seller_sku, "")
        row = dict(sid=str(offer['sid']), asin=offer['asin'], sku=offer['seller_sku'],
                   localSku=offer.get('local_sku') or '')
        from .queue_facts import attach_queue_facts
        attach_queue_facts(conn, [row])
        shop = conn.execute(text('''SELECT Shop_Name, Merchandising, Marketing_Team
            FROM amz_shop_list WHERE sid=:sid'''), {'sid': sid}).mappings().all()
        from .jingpu_queue import JP_GROUPS
        if len(shop) == 1 and shop[0]['Marketing_Team'] in JP_GROUPS:
            from mwkj2_api.inventory_router import _resolve_restock_operator_scope
            owners = _resolve_restock_operator_scope(current_user, db)
            if owners is not None and shop[0]['Merchandising'] not in owners:
                raise HTTPException(403, "无权访问该运营的精铺数据")
            from .jingpu_detail import fetch_precision_row
            precision = fetch_precision_row(conn, sid=row['sid'], asin=row['asin'],
                                             sku=row['sku'], owners=owners)
            if precision:
                precision.update(monthProfit=row.get('monthProfit'),
                                 profitCny=row.get('profitCny'))
                row.update(precision)
        return row


def _offer_launch_info(conn, offer):
    """First sellable inventory is not the Listing creation/submission date."""
    first = fetch_first_available_dates(conn, [offer]).get(first_available_key(offer))
    days = (date.today() - first.date()).days + 1 if first else None
    status = "unknown" if days is None else "new" if days <= 30 else "selling"
    return {
        "firstAvailableAt": local_time(first) if first else None,
        "shelfDate": first.date().isoformat() if first else None,
        "days": days,
        "status": status,
        "label": {"unknown": "首次可售待确认", "new": "新品观察期", "selling": "在售"}[status],
        "source": "fba_history",
        "scope": "offer",
    }


def _apply_offer_launch(main, launch):
    """Do not interpret an empty sales denominator as stockout or decline."""
    main["launch"] = launch
    main["shelf_days"] = launch["days"]
    if not main.get("fba_total_available"):
        main["stock_risk_label"] = "库存待核实"
        return
    sellable = (main.get("fba_breakdown") or {}).get("sellable")
    if sellable is None:
        main["stock_risk_label"] = "可售库存待核实"
    elif sellable <= 0:
        main["stock_risk_label"] = "暂无可售库存"
    elif main.get("avg_30d", 0) <= 0 and main.get("avg_7d", 0) <= 0:
        main["stock_risk_label"] = (
            "新品观察期" if launch["status"] == "new" else "覆盖天数待观察"
        )
        if launch["status"] == "new" and main.get("sales_30d", 0) <= 0:
            main["advice"] = {
                "stock": "先观察动销，再判断备货",
                "price": "新品观察期，暂无衰退调价依据",
                "ad": "结合新品推广计划评估投放",
            }
    else:
        days = main.get("covered_7d")
        main["stock_risk_label"] = (
            "覆盖天数待观察" if days is None else
            "缺货风险" if days < 15 else "关注补货" if days < 30 else "暂无缺货预警"
        )




@router.get("/detail/{asin}/variants")
def detail_variants(asin: str, sid: str = Query(..., min_length=1),
                    seller_sku: str = Query(..., min_length=1),
                    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    from .variant_family import fetch_family
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(current_user, db, conn, None)
        if allowed is not None and sid not in {str(v) for v in allowed}:
            raise HTTPException(403, '无权访问该店铺')
        result = fetch_family(conn, sid, asin.strip().upper(), seller_sku.strip())
        if result is None:
            raise HTTPException(404, '当前店铺未匹配该商品')
        return result


@router.get("/detail/{asin}/listing-info")
def detail_listing_info(
    asin: str,
    sid: str = Query(...),
    seller_sku: str = Query(...),
    local_sku: str = Query(""),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    verify_live: bool = Query(False),
    translate_cn: bool = Query(False),
    refresh_reviews: bool = Query(False),
):
    """分别展示领星快照、本地 SKU 工作台稿件、当前 offer 最近文案动作的历史回读核验。"""
    requested_asin = str(asin or "").strip().upper()
    target_sid = str(sid or "").strip()
    sku = str(seller_sku or "").strip()
    if not requested_asin or not target_sid or not sku:
        raise HTTPException(400, "asin、sid、seller_sku 必须是非空值")

    eng = _get_engine()
    sp_auth: Optional[Dict[str, Any]] = None
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")

        online = _resolve_listing_evidence_offer(conn, requested_asin, target_sid, sku, local_sku)
        if verify_live or refresh_reviews:
            auth_row = conn.execute(text("""
                SELECT sp.seller_id, sp.refresh_token, sp.marketplace_id, sp.region
                FROM amz_shop_list s
                LEFT JOIN sp_shop_auth sp
                  ON sp.name = s.Shop_Name
                 AND sp.marketplace_id = s.marketplace_id
                 AND sp.is_active = 1
                WHERE s.sid = :sid
                ORDER BY sp.id DESC
                LIMIT 1
            """), {"sid": target_sid}).mappings().first()
            if auth_row:
                sp_auth = dict(auth_row)
        launch = _offer_launch_info(conn, online)
        lsku = str(online["local_sku"] or "").strip()
        actions = fetch_offer_actions(conn, online)
        verified, copy_notice = verified_copy(actions, online)
        copy_rows = []
        images = {
            "total": 0,
            "mainCount": 0,
            "artworkCount": 0,
            "primaryReady": False,
            "items": [],
        }
        if lsku:
            copy_rows = conn.execute(text("""
                SELECT version_no, copy_status, title, item_highlights, bullets, description, keywords,
                       created_by, updated_at, is_current
                FROM listing_copy_versions
                WHERE sku = :lsku AND is_current = 1
                ORDER BY (source_type = 'manual') DESC, version_no DESC, updated_at DESC, id DESC
                LIMIT 20
            """), {"lsku": lsku}).mappings().all()
            main_sources = conn.execute(text("""
                SELECT
                  (SELECT id FROM listing_product_images
                   WHERE sku = :lsku AND image_type = 'main'
                     AND source_table IN ('product_main_upload', 'product_main_url')
                     AND COALESCE(status, 'success') = 'success'
                     AND COALESCE(image_url, '') <> ''
                   ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1) AS operator_id,
                  (SELECT image_url FROM listing_product_images
                   WHERE sku = :lsku AND image_type = 'main'
                     AND source_table IN ('product_main_upload', 'product_main_url')
                     AND COALESCE(status, 'success') = 'success'
                     AND COALESCE(image_url, '') <> ''
                   ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1) AS operator_url,
                  (SELECT id FROM productList WHERE sku = :lsku LIMIT 1) AS catalog_id,
                  (SELECT pic_url FROM productList WHERE sku = :lsku LIMIT 1) AS catalog_url,
                  (SELECT id FROM listing_product_images
                   WHERE sku = :lsku AND image_type = 'main'
                     AND source_table = 'xbot_lingxing_upload'
                     AND COALESCE(status, 'success') = 'success'
                     AND COALESCE(image_url, '') <> ''
                   ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1) AS xbot_id,
                  (SELECT image_url FROM listing_product_images
                   WHERE sku = :lsku AND image_type = 'main'
                     AND source_table = 'xbot_lingxing_upload'
                     AND COALESCE(status, 'success') = 'success'
                     AND COALESCE(image_url, '') <> ''
                   ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1) AS xbot_url
            """), {"lsku": lsku}).mappings().first() or {}
            artwork_rows = conn.execute(text("""
                SELECT id, image_url FROM listing_product_images
                WHERE sku = :lsku AND image_type = 'artwork'
                  AND COALESCE(status, 'success') = 'success'
                  AND COALESCE(image_url, '') <> ''
                ORDER BY sort_order, id
            """), {"lsku": lsku}).mappings().all()
            images = _build_workbench_image_payload(
                [
                    {
                        "id": main_sources.get("operator_id"),
                        "image_url": main_sources.get("operator_url"),
                        "source": "operator",
                    },
                    {
                        "id": main_sources.get("catalog_id"),
                        "image_url": main_sources.get("catalog_url"),
                        "source": "catalog",
                    },
                    {
                        "id": main_sources.get("xbot_id"),
                        "image_url": main_sources.get("xbot_url"),
                        "source": "xbot",
                    },
                ],
                [dict(row) for row in artwork_rows],
            )
    live_listing = (
        _verify_sp_api_listing_copy(
            auth=sp_auth, asin=requested_asin, seller_sku=sku,
        )
        if verify_live else {
            "status": "not_checked", "checkedAt": None,
            "detail": "进入 Listing 页签后按需读取 Amazon 在线文案。", "copy": None,
        }
    )
    from .preanalysis_store import read_reviews
    saved_reviews = read_reviews(target_sid, requested_asin, sku) if not refresh_reviews else None
    has_reviews = _to_int_or_none(online.get("review_num")) != 0
    review_insights = (
        fetch_review_insights(
            sp_auth, requested_asin, force_refresh=refresh_reviews,
        )
        if refresh_reviews and has_reviews
        else {
            "status": "not_checked" if has_reviews else "no_data",
            "detail": (
                "点击获取并翻译评论，按需读取 Amazon 评论洞察。"
                if has_reviews
                else "当前评价数为 0，未查询评论洞察。"
            ),
            "source": "Amazon Customer Feedback API",
            "positiveTopics": [],
            "negativeTopics": [],
        }
    )
    public_reviews = (
        fetch_public_reviews(
            sp_auth, requested_asin, force_refresh=refresh_reviews,
        )
        if refresh_reviews and has_reviews
        else {
            "status": "not_checked" if has_reviews else "no_data",
            "detail": (
                "点击获取并翻译评论，按需读取 Amazon 前台评价。"
                if has_reviews
                else "当前评价数为 0，未查询逐条评价。"
            ),
            "source": "Amazon 公开评价页",
            "reviews": [],
        }
    )
    if saved_reviews:
        review_insights = saved_reviews["reviewInsights"]
        public_reviews = saved_reviews["publicReviews"]
    live_copy = live_listing.get("copy")
    if live_copy:
        live_copy = {
            **live_copy,
            "checkedAt": live_listing.get("checkedAt"),
            "sourceNote": "Amazon Listings Items API 在线只读结果；后台搜索词可能不在响应中返回。",
        }
    workspace = workspace_copy(copy_rows)
    translations = (
        translate_copy_bundle(
            {
                "liveCopy": live_copy,
                "verifiedCopy": verified,
                "workspaceCopy": workspace,
            }
        )
        if translate_cn and not refresh_reviews
        else {}
    )
    for name, copy in (
        ("liveCopy", live_copy),
        ("verifiedCopy", verified),
        ("workspaceCopy", workspace),
    ):
        if copy and name in translations:
            copy["translationCn"] = translations[name]
    if translate_cn and not saved_reviews and public_reviews.get("reviews"):
        from .preanalysis_store import reuse_translations
        missing = reuse_translations(public_reviews["reviews"],
            read_reviews(target_sid, requested_asin, sku, include_expired=True))
        review_translations = translate_review_bundle(missing) if missing else {}
        for review in public_reviews["reviews"]:
            translation = review_translations.get(str(review.get("id") or ""))
            if translation:
                review["translationCn"] = translation
    if refresh_reviews and public_reviews.get("status") in {"available", "no_data"}:
        from .preanalysis_store import save_reviews
        try:
            save_reviews(target_sid, requested_asin, sku, {
                "reviewInsights": review_insights, "publicReviews": public_reviews,
            })
        except SQLAlchemyError:
            import logging
            logging.getLogger(__name__).warning("event=preanalysis.review_cache_write_failed")
    return {
        "asin": requested_asin,
        "online": ({
            
            "title": str(online["item_name"] or ""),
            "price": str(online["listing_price"] or ""),
            "currency": str(online["currency_code"] or ""),
            "reviewNum": str(online["review_num"] or ""),
            "lastStar": str(online["last_star"] or ""),
            "category": str(online.get("seller_category") or ""),
            "categoryRank": str(online.get("seller_rank") or ""),
            "smallCategory": _small_category(online.get("small_rank")),
            "syncedAt": local_time(online["synced_at"]),
            "syncedNote": "领星同步快照，非实时在线内容",
        } if online else None),
        "workspaceCopy": workspace,
        "verifiedCopy": verified,
        "liveCopy": live_copy,
        "liveCopyStatus": live_listing.get("status"),
        "liveCopyNote": live_listing.get("detail"),
        "reviewInsights": review_insights,
        "publicReviews": public_reviews,
        "copyNotice": copy_notice,
        "images": images,
        "localSku": lsku,
        "launch": launch,
        "spApiNote": "在线文案通过 SP-API 只读核对并缓存 10 分钟；不写 Listing 记录，也不能证明后台搜索词已被收录。",
    }




@router.get("/detail/{asin}/changes")
def detail_changes(
    asin: str,
    sid: str = Query(...),
    seller_sku: str = Query(...),
    local_sku: str = Query(""),
    verify_live: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """产品近 90 天历史变更记录，多源合并(全部只读):

    1. `ad_ops_price_log` —— 系统自动调价(滞销降价等),带前后价与理由;
       api_note 里「受理≠生效」的口径原样透传,不粉饰成已生效。
    2. `listing_copy_audit_backup` —— 文案批量改版(按本地 SKU,字段级 old→new)。
    3. `plc_change_log` —— 门户生命周期字段级变更(美工/开品等,带操作人)。
    4. 等级快照逐日 `current_price` 差分 —— **推断**的价格变化:只知道价变了,
       不知道谁改的;人工在领星改价不会进任何日志表,这是唯一能看到它的途径。
    5. ops_action_log 精确 offer 执行动作 + listing_product_events 本地 SKU 文案事件。

    广告调整台账独立返回 adChanges，不混入文案或内部判断记录。
    """
    requested_asin = str(asin or "").strip().upper()
    target_sid = str(sid or "").strip()
    sku = str(seller_sku or "").strip()
    if not requested_asin or not target_sid or not sku:
        raise HTTPException(400, "asin、sid、seller_sku 必须是非空值")

    events: List[Dict[str, Any]] = []
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")

        offer = _resolve_listing_evidence_offer(conn, requested_asin, target_sid, sku, local_sku)
        shop = str(offer.get("shop_name") or "")
        lsku = str(offer.get("local_sku") or "").strip()
        for action in fetch_offer_actions(conn, offer):
            event = action_event(action, offer)
            if event:
                events.append(event)

        for r in conn.execute(text("""
            SELECT change_date, action, before_price, after_price, currency,
                   reason, api_note, verified, created_at
            FROM ad_ops_price_log
            WHERE shop_name = :shop AND seller_sku = :sku
              AND created_at >= DATE_SUB(NOW(), INTERVAL 90 DAY)
            ORDER BY created_at DESC LIMIT 30
        """), {"shop": shop, "sku": sku}).mappings().all():
            events.append({
                "date": _fmt_day(r["created_at"], with_time=True),
                "kind": "price",
                "title": f"系统调价({r['action'] or '—'})",
                "before": str(r["before_price"] or ""),
                "after": str(r["after_price"] or ""),
                "actor": "定价系统",
                "sourceLabel": "系统调价日志",
                "scope": "offer",
                "note": (str(r["reason"] or "")[:120]
                         + (" · " + str(r["api_note"] or "") if r["api_note"] else "")),
            })

        if lsku:
            for r in conn.execute(text("""
                SELECT batch, col_name, old_value, new_value, created_at
                FROM listing_copy_audit_backup
                WHERE sku = :lsku AND created_at >= DATE_SUB(NOW(), INTERVAL 90 DAY)
                ORDER BY created_at DESC LIMIT 40
            """), {"lsku": lsku}).mappings().all():
                events.append({
                    "date": _fmt_day(r["created_at"], with_time=True),
                    "kind": "copy",
                    "title": f"文案改版:{r['col_name'] or '—'}",
                    "before": str(r["old_value"] or "") or "(空)",
                    "after": str(r["new_value"] or "") or "(空)",
                    "actor": "文案批量任务",
                    "sourceLabel": "工作台文案历史",
                    "scope": "local_sku",
                    "note": f"批次 {r['batch'] or '—'}",
                })
            for r in conn.execute(text("""
                SELECT id, event_type, actor, event_detail, occurred_at, created_at
                FROM listing_product_events
                WHERE sku = :lsku AND event_type IN ('AI_GENERATE', 'OPS_COPY_EDIT')
                  AND COALESCE(occurred_at, created_at) >= DATE_SUB(NOW(), INTERVAL 90 DAY)
                ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC LIMIT 40
            """), {"lsku": lsku}).mappings().all():
                detail = json_object(r["event_detail"])
                field_labels = {"title": "标题", "item_highlights": "商品亮点", "bullets": "五点描述",
                                "description": "产品描述", "keywords": "后台搜索词", "search_terms": "后台搜索词"}
                fields = []
                if r["event_type"] == "AI_GENERATE":
                    parsed = json_object(detail.get("parsed"))
                    fields = [{"label": label, "before": "", "after": str(parsed[field])}
                              for field, label in field_labels.items() if isinstance(parsed.get(field), str)]
                else:
                    changed = json_object(detail.get("changed"))
                    fields = [{"label": label, "before": str(json_object(changed[field]).get("old") or ""),
                               "after": str(json_object(changed[field]).get("new") or "")}
                              for field, label in field_labels.items() if field in changed]
                events.append({"id": f"listing_product_events:{r['id']}",
                               "date": local_time(r["occurred_at"] or r["created_at"]), "kind": "copy",
                               "title": "AI 生成工作台文案" if r["event_type"] == "AI_GENERATE" else "运营编辑工作台文案",
                               "actor": str(r["actor"] or ""), "sourceLabel": "Listing 工作台事件",
                               "scope": "local_sku", "statusLabel": "本地稿件记录", "fields": fields,
                               "before": "", "after": "", "recordedAt": local_time(r["created_at"]),
                               "note": "按本地 SKU 关联的共享稿件，不代表当前 offer 已提交或生效。"
                               + ("编辑日志源表可能仅保存每字段前 300 字。" if r["event_type"] == "OPS_COPY_EDIT" else "")})
            for r in conn.execute(text("""
                SELECT domain, field, before_value, after_value, actor_name,
                       source, occurred_at
                FROM plc_change_log
                WHERE sku = :lsku AND occurred_at >= DATE_SUB(NOW(), INTERVAL 90 DAY)
                  AND COALESCE(domain, '') <> 'ad'
                  AND COALESCE(src_table, '') <> 'ad_adjustment_log'
                ORDER BY occurred_at DESC LIMIT 40
            """), {"lsku": lsku}).mappings().all():
                events.append({
                    "date": _fmt_day(r["occurred_at"], with_time=True),
                    "kind": "lifecycle",
                    "title": f"{r['domain'] or ''}·{r['field'] or ''}",
                    "before": str(r["before_value"] or "") or "(空)",
                    "after": str(r["after_value"] or "") or "(空)",
                    "actor": r["actor_name"] or str(r["source"] or ""),
                    "sourceLabel": "生命周期日志",
                    "scope": "local_sku",
                    "note": "",
                })

        price_rows = conn.execute(text("""
            SELECT snapshot_date, current_price
            FROM puhuo_listing_grade_snapshot
            WHERE shop_name = :shop AND asin = :asin AND seller_sku = :sku
              AND snapshot_date >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
              AND current_price IS NOT NULL
            ORDER BY snapshot_date LIMIT 100
        """), {"shop": shop, "asin": requested_asin, "sku": sku}).all()
        logged_days = {e["date"][:10] for e in events if e["kind"] == "price"}
        prev_price = None
        for day, price in price_rows:
            cur = float(price or 0)
            if prev_price is not None and cur > 0 and abs(cur - prev_price) >= 0.01:
                day_text = _fmt_day(day)
                
                if day_text not in logged_days:
                    events.append({
                        "date": day_text,
                        "kind": "price_inferred",
                        "title": "售价变化（推断）",
                        "before": f"{prev_price:g}",
                        "after": f"{cur:g}",
                        "actor": "未知（快照差分,人工改价不进日志）",
                        "sourceLabel": "等级快照差分",
                        "scope": "offer",
                        "note": "来自等级快照逐日价格,只能定位到天",
                    })
            if cur > 0:
                prev_price = cur

    
    try:
        with eng.connect() as ad_conn:
            ad_changes = fetch_ad_changes(ad_conn, offer)
            history_context = None
            if verify_live is True:
                try:
                    history_context = load_ad_history_context(ad_conn, offer)
                except SQLAlchemyError:
                    pass  
    except SQLAlchemyError:
        ad_changes = {"status": "unavailable", "events": [], "partial": False,
                      "note": "广告调整台账读取失败，无法确认是否有记录，请重试。"}
        history_context = None
    official_history = None
    if verify_live is True:
        official_history = (fetch_official_ad_history(offer, *history_context) if history_context else
                            {"sources": [], "note": "广告身份读取失败，无法查询官方历史。", "checkedAt": ""})
    events.sort(key=lambda e: e["date"], reverse=True)
    return {
        "asin": requested_asin,
        "available": bool(events),
        "events": events[:100],
        "adChanges": ad_changes,
        "officialAdHistory": official_history,
        "adChangeNote": ad_changes["note"],
    }


def _fmt_day(v, with_time: bool = False):
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ")[:19] if with_time else v.isoformat()[:10]
    return str(v)[:19 if with_time else 10]




@router.get("/detail/{asin}/lifecycle")
def detail_lifecycle(
    asin: str,
    sid: str = Query(...),
    local_sku: str = Query(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    seller_sku: str = Query(""),
):
    """See the collaboration README for environment and data scope."""
    target_sid = str(sid or "").strip()
    requested_asin = str(asin or "").strip().upper()
    seller = str(seller_sku or "").strip()
    sku = str(local_sku or "").strip()
    if not target_sid or not sku or not requested_asin:
        raise HTTPException(400, "asin、sid 和 local_sku 必须是非空值")

    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, None)
        if sid_filter == []:
            raise HTTPException(403, "无可见店铺")
        if sid_filter is not None and target_sid not in {str(v) for v in sid_filter}:
            raise HTTPException(403, "无权访问该店铺")
        
        if not seller:
            candidates = conn.execute(text("""
                SELECT seller_sku FROM listing
                WHERE sid = :sid AND asin = :asin AND status = '1' AND is_delete = '0'
                LIMIT 2
            """), {"sid": target_sid, "asin": requested_asin}).mappings().all()
            if len(candidates) != 1:
                raise HTTPException(409 if candidates else 404, "请提供当前商品的 Seller SKU")
            seller = str(candidates[0]["seller_sku"] or "").strip()
        offer = _resolve_listing_evidence_offer(conn, requested_asin, target_sid, seller, sku)
        sku = str(offer["local_sku"] or "").strip()
        launch = _offer_launch_info(conn, offer)

    try:
        from product_lifecycle.services import lifecycle_query as lq

        data = lq.get_timeline(eng, sku, offer=offer)
    except Exception:
        
        return {"localSku": sku, "available": False,
                "note": "生命周期数据暂时不可用"}

    if not data:
        return {
            "localSku": sku,
            "available": False,
            
            "note": "该本地 SKU 不在生命周期物化表中（可能是新品，夜间跑批尚未覆盖）",
        }
    if launch["status"] == "new" and (data.get("clearanceEvidence") or {}).get("status") in {"candidate", "none"}:
        data = {**data, "stage": "new_launch", "stageLabel": "新品观察期",
                "stageSince": launch["shelfDate"], "stageScope": "offer"}
    return {
        "localSku": sku,
        "available": True,
        "evidenceScope": "local_sku",
        "offerAttribution": False,
        "launch": launch,
        **data,
    }
