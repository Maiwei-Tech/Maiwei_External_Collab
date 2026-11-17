"""Read-only clearance evidence: automated candidates are not clearance decisions."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import text




MANUAL_CLEARANCE_AT_SQL = """CASE
    WHEN ci.stage IN ('cutting', 'thin', 'to_clear')
     AND ci.last_action_at IS NOT NULL
     AND ci.last_action_at >= ci.entered_at
     AND TRIM(COALESCE(ci.last_action_by, '')) <> ''
     AND LOWER(TRIM(ci.last_action_by)) NOT IN ('system', 'auto', 'scheduler')
    THEN ci.last_action_at ELSE NULL END"""

COMPLETED_CLEARANCE_AT_SQL = """(
    SELECT MIN(ca.done_at) FROM clearance_action ca
    WHERE ca.shop = ci.shop AND ca.seller_sku = ci.seller_sku
      AND ca.item_id = ci.id
      AND ca.action IN ('cut_price', 'build_removal')
      AND ca.status = 'done' AND ca.done_at IS NOT NULL
      AND ca.done_at >= ci.entered_at
)"""

CONFIRMED_CLEARANCE_AT_SQL = f"""CASE
    WHEN ({MANUAL_CLEARANCE_AT_SQL}) IS NULL THEN {COMPLETED_CLEARANCE_AT_SQL}
    WHEN {COMPLETED_CLEARANCE_AT_SQL} IS NULL THEN ({MANUAL_CLEARANCE_AT_SQL})
    ELSE LEAST(({MANUAL_CLEARANCE_AT_SQL}), {COMPLETED_CLEARANCE_AT_SQL}) END"""

_MAX_OFFERS = 200
_MAX_ITEMS = 100


def fetch_clearance_evidence(
    conn, sku: str, *, offer: Optional[Dict[str, Any]] = None,
    materialized_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve current listing identity before indexed shop + Seller SKU reads.

    A historical clearance_item.local_sku may be stale after a variant remap.
    Truncated/failed evidence stays unknown, never silently becomes "none".
    """
    result: Dict[str, Any] = {
        "status": "none", "scope": "offer" if offer else "local_sku",
        "at": None, "refId": None, "candidateCount": 0,
    }
    params: Dict[str, Any] = {"sku": sku}
    where = "l.local_sku = :sku"
    if offer is not None:
        if not all(str(offer.get(k) or "").strip()
                   for k in ("sid", "asin", "seller_sku")):
            return {**result, "status": "unknown"}
        params.update({k: str(offer[k]).strip() for k in ("sid", "asin", "seller_sku")})
        where += " AND l.sid = :sid AND l.seller_sku = :seller_sku AND l.asin = :asin"
    targets = conn.execute(text(f"""
        SELECT l.sid, l.asin, l.seller_sku, s.Shop_Name AS shop
        FROM listing l JOIN amz_shop_list s ON s.sid = l.sid
        WHERE {where}
        ORDER BY l.sid, l.seller_sku LIMIT {_MAX_OFFERS + 1}
    """), params).mappings().all()
    if len(targets) > _MAX_OFFERS or (offer is not None and len(targets) != 1):
        return {**result, "status": "unknown"}

    rows = []
    for target in targets:
        items = conn.execute(text(f"""
            SELECT ci.id, ci.entered_at, ci.stage,
                   {CONFIRMED_CLEARANCE_AT_SQL} AS confirmed_at
            FROM clearance_item ci
            WHERE ci.shop = :shop AND ci.seller_sku = :seller_sku
              AND ci.asin = :asin
            ORDER BY ci.entered_at DESC, ci.id DESC LIMIT {_MAX_ITEMS + 1}
        """), dict(target)).mappings().all()
        if len(items) > _MAX_ITEMS:
            result["status"] = "unknown"
        rows.extend(items[:_MAX_ITEMS])

    
    
    
    if not offer and not targets and str(materialized_ref or "").isdigit():
        rows = conn.execute(text(f"""
            SELECT ci.id, ci.entered_at, ci.stage,
                   {CONFIRMED_CLEARANCE_AT_SQL} AS confirmed_at
            FROM clearance_item ci WHERE ci.id = :id AND ci.local_sku = :sku
        """), {"id": int(materialized_ref), "sku": sku}).mappings().all()
    elif not targets:
        result["status"] = "unknown"
    confirmed = [r for r in rows if r.get("confirmed_at") is not None]
    result["candidateCount"] = sum(r.get("confirmed_at") is None for r in rows)
    if confirmed:
        first = min(confirmed, key=lambda r: (str(r["confirmed_at"]), int(r["id"])))
        result.update(status="confirmed", at=first["confirmed_at"], refId=str(first["id"]))
    elif result["status"] != "unknown" and rows:
        result["status"] = "candidate"
    return result
