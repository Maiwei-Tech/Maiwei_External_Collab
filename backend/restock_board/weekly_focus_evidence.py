"""Explicit-generation evidence adapters; never used by the queue GET.

Source completeness and time gates are derived here, not accepted from browsers.
All external reads must run without holding a business database connection.
"""
from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from time import monotonic

from restock_board.profit_evidence import fetch_profit_evidence_batch
from restock_board.weekly_focus_source import offer_key, query_offer_key
from restock_board.weekly_focus_opportunities import number


CN = ZoneInfo("Asia/Shanghai")


def recent(value, now, *, hours=24):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=CN)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CN)
    return timedelta(0) <= now - moment <= timedelta(hours=hours)


def verified_profit(evidence, *, now):
    result = dict(evidence or {})
    today = now.astimezone(CN).date() if now.tzinfo else now.date()
    result["fresh"] = bool(
        result.get("available") is True
        and result.get("source") == "lingxing.OrderProfit.gross_profit"
        and result.get("currency") == "CNY"
        and result.get("periodStart") == (today - timedelta(days=29)).isoformat()
        and result.get("periodEnd") == today.isoformat()
        and recent(result.get("dataThrough"), now)
    )
    return result


def attach_generation_profits(portfolio, *, now):
    """Bound upstream request size; retain complete coverage, not a top-N shortcut.

    The existing client serializes calls and rejects ambiguous profit rows. This
    adapter returns per-Listing evidence plus a coverage gate. A failed read must
    not be committed as a successfully evaluated empty weekly batch.
    """
    rows = deepcopy(list(portfolio))
    started = monotonic()
    keys = sorted({query_offer_key(c) for r in rows for c in r["children"]
                   if all(query_offer_key(c))})
    profits = {}
    for offset in range(0, len(keys), 50):
        response = fetch_profit_evidence_batch(None, keys[offset:offset + 50])
        for key, evidence in response.items():
            normalized = (str(key[0]).strip(), str(key[1]).strip().upper(), str(key[2]).strip().casefold())
            profits[normalized] = verified_profit(evidence, now=now + timedelta(seconds=monotonic() - started))
    available = 0
    for listing in rows:
        for child in listing["children"]:
            evidence = profits.get(offer_key(child), {"available": False, "fresh": False})
            child["profitEvidence"] = evidence
            available += int(evidence.get("fresh") is True)
        
        
        
        children = listing["children"]
        sales_complete = bool(listing.get("identityComplete") and children) and all(
            child["profitEvidence"].get("fresh") is True
            and number(child["profitEvidence"].get("units")) is not None
            and number(child["profitEvidence"].get("units")) >= 0
            for child in children)
        listing["metrics"] = {**listing.get("metrics", {}),
            "salesComplete": sales_complete,
            "sales30d": sum(number(c["profitEvidence"]["units"]) for c in children) if sales_complete else None,
            "salesSource": "lingxing.OrderProfit.volume",
            "salesStart": (now.date() - timedelta(days=29)).isoformat(),
            "salesEnd": now.date().isoformat()}
    total = sum(len(r["children"]) for r in rows)
    return rows, dict(totalOffers=total, verifiedOffers=available,
                      complete=available == total, source="lingxing.OrderProfit")
