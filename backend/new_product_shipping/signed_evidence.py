"""Read verified parcel receipts; use the stock tool's complete-PO receipt rule, no HTTP."""
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from restock_board.purchase_action_models import PurchaseAction, PurchaseTraceCache
from restock_board.purchase_actions import trace_carrier, trace_key, trace_config, now
from logistics_query.service import confirmed
from restock_board.purchase_trace_stock_cache import signed_results, allow_stock_fallback
from stock_check.core.stock_query import breakdowns


def load_signed_orders(conn, db, user_id, order_sns):
    if not order_sns:
        return {}
    query = text("""SELECT order_sn, logistics_company, logistics_order_no
                    FROM erp_purchase_order_logistics
                    WHERE order_sn IN :orders AND is_deleted = 0
                      AND logistics_order_no IS NOT NULL AND logistics_order_no <> ''""").bindparams(
                        bindparam("orders", expanding=True))
    logistics = []
    for start in range(0, len(order_sns), 500):
        logistics.extend(conn.execute(query, {"orders": order_sns[start:start + 500]}).mappings())
    try:
        _, _, carriers = trace_config()
    except HTTPException:
        carriers = {}
    tracks, order_tracks, rows = {}, {}, []
    for row in logistics:
        tracking = str(row["logistics_order_no"]).strip().upper()
        company = str(row["logistics_company"] or "").strip()
        if not tracking:
            continue
        carrier = trace_carrier(company, carriers)
        key = trace_key(carrier or company, tracking)
        tracks[key] = {"key": key, "tracking": tracking, "carrier": carrier, "company": company}
        order_tracks.setdefault(row["order_sn"], set()).add(key)
        
        rows.append(dict(sku=row["order_sn"], order_sn=row["order_sn"], item_id=row["order_sn"],
                         qty=1, sid="0", number=tracking, company=company))
    if not tracks:
        return {}
    proofs = signed_results([track for track in tracks.values() if track["carrier"]], now())
    keys = list(tracks)
    existing_keys = set()
    for start in range(0, len(keys), 500):
        for cached in db.query(PurchaseTraceCache).filter(PurchaseTraceCache.key.in_(keys[start:start + 500])):
            existing_keys.add(cached.key)
            if cached.status == "signed" and confirmed(cached.result):
                proofs[cached.key] = dict(status="signed", signed_at=cached.signed_at or "", source="物流签收")
            elif not allow_stock_fallback(cached):
                proofs.pop(cached.key, None)

    
    seen = set()
    actions = db.query(PurchaseAction).filter_by(owner_id=user_id, kind="trace").order_by(
        PurchaseAction.created_at.desc()).limit(200).all()
    for action in actions:
        for index, track in enumerate(action.payload.get("tracks", [])):
            tracking = str(track.get("tracking") or "").strip().upper()
            key = track.get("key")
            if not key and not track.get("carrier") and not track.get("company"):
                matches = [key for key, value in tracks.items() if value["tracking"] == tracking]
                key = matches[0] if len(matches) == 1 else None  
            if key not in tracks or tracks[key]["tracking"] != tracking or key in seen:
                continue
            result = action.result.get(str(index), {})
            if not result:
                continue
            seen.add(key)
            if key not in existing_keys and confirmed(result):
                proofs.setdefault(key, dict(status="signed", signed_at=result.get("signed_at") or "", source="物流签收"))

    def lookup(number, company):
        key = trace_key(trace_carrier(company, carriers) or company, number)
        return {"detail": "", **proofs.get(key, dict(status="unavailable", signed_at=""))}
    data = SimpleNamespace(open_orders=lambda *_: rows, open_plans=lambda *_: [])
    totals = breakdowns(data, SimpleNamespace(lookup=lookup), list(order_tracks), "", None, {})
    verified = {}
    for order_sn, detail in totals.items():
        parcel_keys = order_tracks[order_sn]
        if detail.signed != 1 or not parcel_keys <= proofs.keys():
            continue
        stock = [proofs[key] for key in parcel_keys if proofs[key].get("source") == "stock_query_cache"]
        verified[order_sn] = dict(tracking=", ".join(sorted(tracks[key]["tracking"] for key in parcel_keys)),
                                 signed_at=detail.signed_at,
                                 source="批量库存签收记录" if stock else "物流签收")
        if stock:
            verified[order_sn]["queried_at"] = max(proof["queried_at"] for proof in stock)
    return verified
