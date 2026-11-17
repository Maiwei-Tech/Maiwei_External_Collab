"""Read-only product overview evidence for one selected store listing.

Traffic reports are native to shop + child ASIN and do not contain Seller SKU.
They must never fall back to another shop's row.  Advertising and Listing
snapshots have Seller SKU and are therefore attributed to the selected offer.
"""

from __future__ import annotations

import ast
import json
from datetime import date, datetime
from typing import Any, Dict, Optional

from sqlalchemy import text

from .queries import fetch_ad_daily_for_offer


def _number(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> Optional[int]:
    number = _number(value)
    return int(number) if number is not None else None


def _timestamp(value: Any) -> Optional[str]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _sub_rank(value: Any) -> Dict[str, Any]:
    if value in (None, ""):
        return {"name": "", "rank": None}
    parsed: Any = value
    if isinstance(value, str):
        for loader in (json.loads, ast.literal_eval):
            try:
                parsed = loader(value)
                break
            except (ValueError, SyntaxError, TypeError, json.JSONDecodeError):
                continue
    if isinstance(parsed, list) and parsed:
        parsed = parsed[0]
    if not isinstance(parsed, dict):
        return {"name": "", "rank": None}
    return {
        "name": str(parsed.get("category") or parsed.get("name") or ""),
        "rank": _integer(parsed.get("rank")),
    }


def _conversion(conn, *, shop_name: str, asin: str) -> Dict[str, Any]:
    unavailable = {
        "available": False,
        "sessions": None,
        "pageViews": None,
        "unitsOrdered": None,
        "orderedSales": None,
        "currency": "",
        "rate": None,
        "buyBoxRate": None,
        "periodStart": None,
        "periodEnd": None,
        "updatedAt": None,
        "scope": "shop_asin",
        "offerAttribution": False,
        "note": "当前同步表未匹配本店链接；未借用其它店铺的 ASIN 数据。",
    }
    if not shop_name:
        return {**unavailable, "note": "店铺身份缺失，未查询链接转化率。"}
    try:
        row = conn.execute(
            text(
                """
                SELECT asin, shop, sessions, page_views, units_ordered,
                       ordered_sales, currency, unit_session_pct, buybox_pct,
                       window_start, window_end, updated_at
                FROM ph_sales_traffic
                WHERE asin = :asin AND shop = :shop
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ),
            {"asin": asin, "shop": shop_name},
        ).mappings().first()
    except Exception:
        return {**unavailable, "note": "链接转化率同步表暂不可用。"}
    if not row:
        return unavailable
    source_pct = _number(row.get("unit_session_pct"))
    return {
        "available": True,
        "sessions": _integer(row.get("sessions")) or 0,
        "pageViews": _integer(row.get("page_views")) or 0,
        "unitsOrdered": _integer(row.get("units_ordered")) or 0,
        "orderedSales": _number(row.get("ordered_sales")) or 0.0,
        "currency": str(row.get("currency") or ""),
        
        "rate": round(source_pct / 100, 6) if source_pct is not None else None,
        "buyBoxRate": (
            round(float(row.get("buybox_pct")) / 100, 6)
            if _number(row.get("buybox_pct")) is not None
            else None
        ),
        "periodStart": str(row.get("window_start") or "") or None,
        "periodEnd": str(row.get("window_end") or "") or None,
        "updatedAt": _timestamp(row.get("updated_at")),
        "scope": "shop_asin",
        "offerAttribution": False,
        "note": "Amazon 店铺 + 子 ASIN 流量报告；同店同 ASIN 多个 Seller SKU 时共享。",
    }


def _ads(conn, *, shop_name: str, asin: str, seller_sku: str) -> Dict[str, Any]:
    unavailable = {
        "available": False,
        "impressions": None,
        "clicks": None,
        "orders": None,
        "units": None,
        "cost": None,
        "sales": None,
        "ctr": None,
        "cpc": None,
        "cvr": None,
        "acos": None,
        "activeDays": 0,
        "dataThrough": None,
        "scope": "offer",
        "offerAttribution": True,
        "note": "近 30 天商品广告日报未匹配当前 Offer。",
    }
    try:
        rows = fetch_ad_daily_for_offer(
            conn,
            shop_name=shop_name,
            seller_sku=seller_sku,
            asin=asin,
            days=30,
        )
    except Exception:
        return {**unavailable, "note": "商品广告日报暂不可用。"}
    if not rows:
        return unavailable
    impressions = sum(int(row.get("impressions") or 0) for row in rows)
    clicks = sum(int(row.get("clicks") or 0) for row in rows)
    orders = sum(int(row.get("orders") or 0) for row in rows)
    units = sum(int(row.get("units") or 0) for row in rows)
    cost = sum(float(row.get("cost") or 0) for row in rows)
    sales = sum(float(row.get("sales") or 0) for row in rows)
    return {
        "available": True,
        "impressions": impressions,
        "clicks": clicks,
        "orders": orders,
        "units": units,
        "cost": round(cost, 2),
        "sales": round(sales, 2),
        "ctr": round(clicks / impressions, 6) if impressions else None,
        "cpc": round(cost / clicks, 4) if clicks else None,
        "cvr": round(orders / clicks, 6) if clicks else None,
        "acos": round(cost / sales, 6) if sales else None,
        "activeDays": len(rows),
        "dataThrough": max(str(row.get("date") or "") for row in rows) or None,
        "scope": "offer",
        "offerAttribution": True,
        "note": "本地商品广告日报；未触发外部在线核验。",
    }


def _listing(conn, *, sid: str, asin: str, seller_sku: str) -> Dict[str, Any]:
    unavailable = {
        "available": False,
        "reviewCount": None,
        "rating": None,
        "categoryRank": "",
        "category": "",
        "subCategory": "",
        "subCategoryRank": None,
        "syncedAt": None,
        "scope": "offer",
        "offerAttribution": True,
        "note": "Listing 同步快照未匹配当前 Offer。",
    }
    try:
        row = conn.execute(
            text(
                """
                SELECT l.review_num, l.last_star, l.seller_rank,
                       l.seller_category, l.small_rank, l.synced_at
                FROM listing l
                WHERE l.sid = :sid
                  AND UPPER(TRIM(l.asin)) = :asin
                  AND LOWER(TRIM(l.seller_sku)) = :seller_sku
                  AND l.status = '1' AND l.is_delete = '0'
                LIMIT 1
                """
            ),
            {
                "sid": sid,
                "asin": asin.upper(),
                "seller_sku": seller_sku.casefold(),
            },
        ).mappings().first()
    except Exception:
        return {**unavailable, "note": "Listing 同步快照暂不可用。"}
    if not row:
        return unavailable
    sub_rank = _sub_rank(row.get("small_rank"))
    return {
        "available": True,
        "reviewCount": _integer(row.get("review_num")) or 0,
        "rating": _number(row.get("last_star")) or 0.0,
        "categoryRank": str(row.get("seller_rank") or ""),
        "category": str(row.get("seller_category") or "").strip(),
        "subCategory": sub_rank["name"],
        "subCategoryRank": sub_rank["rank"],
        "syncedAt": _timestamp(row.get("synced_at")),
        "scope": "offer",
        "offerAttribution": True,
        "note": "当前 Offer 的领星 Listing 同步快照。",
    }


def fetch_product_overview(
    conn,
    *,
    sid: str,
    asin: str,
    seller_sku: str,
    shop_name: str,
) -> Dict[str, Any]:
    """Return independently-failable overview evidence for one selected listing."""
    return {
        "conversion": _conversion(conn, shop_name=shop_name, asin=asin),
        "ads": _ads(
            conn,
            shop_name=shop_name,
            asin=asin,
            seller_sku=seller_sku,
        ),
        "listing": _listing(
            conn,
            sid=sid,
            asin=asin,
            seller_sku=seller_sku,
        ),
    }
