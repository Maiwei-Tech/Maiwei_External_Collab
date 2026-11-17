"""Generation boundary for trusted, complete server-side operator portfolios.

No browser-provided evidence, source queries, commits or scheduled side effects.
The source adapter must certify full scope and source watermarks before calling.
"""
from restock_board.weekly_focus_opportunities import (
    build_focus_candidates, classify_profit_bands, number, profit_total,
)
from restock_board.weekly_focus_store import freeze_weekly_batch


def generate_verified_batch(db, *, owner_user_id, operator, portfolio,
                            scope_complete, sources_fresh, today):
    rows = list(portfolio)
    if scope_complete is not True or sources_fresh is not True:
        raise ValueError("Incomplete or stale operator source scope")
    if not operator or any(row.get("operator") != operator for row in rows):
        raise ValueError("One canonical operator required")
    keys = [(str(row["sid"]), row["listingAsin"]) for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate Listing in operator portfolio")
    for row in rows:
        if (profit_total(row) or 0) <= 0:
            continue
        for child in row["children"]:
            profit = child.get("profitEvidence", {})
            if ((number(profit.get("profitCny")) or 0) > 0
                    and (number(profit.get("units")) or 0) > 0
                    and profit.get("averageSalePriceComplete") is not True):
                raise ValueError("Cannot generate with unknown promotion average sale price")
    candidates, evidence = build_focus_candidates(rows)
    if rows and not candidates:
        if any(profit_total(row) is None
               or row.get("metrics", {}).get("salesComplete") is not True for row in rows):
            raise ValueError("Cannot freeze empty batch with unknown metric coverage")
        
        bands = classify_profit_bands(rows)
        for row in rows:
            for child in row["children"]:
                if profit_total(row) > 0:
                    stock = child.get("stockSnapshotEvidence", {})
                    if not (stock.get("available") is True and stock.get("fresh") is True
                            and stock.get("asOf")):
                        raise ValueError("Cannot freeze empty batch with unknown promotion stock")
                if bands[(row["sid"], row["listingAsin"])] != "bottom":
                    continue
                for field in ("supplyEvidence", "adOpportunityEvidence"):
                    item = child.get(field, {})
                    if not (item.get("complete") is True and item.get("fresh") is True
                            and item.get("asOf") and isinstance(item.get("responseTaken"), bool)):
                        raise ValueError("Cannot freeze empty batch with unknown action coverage")
    return freeze_weekly_batch(db, owner_user_id=owner_user_id,
        candidates=candidates, evidence_by_key=evidence,
        today=today, source_as_of=today)
