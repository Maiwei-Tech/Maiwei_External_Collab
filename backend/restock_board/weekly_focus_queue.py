"""Listing-level projection of frozen focus picks and the settling pool.

No selection or writes occur here. The caller supplies freshly authorized portfolio
and owner-authorized picks; display filters cannot create or replace weekly picks.
"""
from datetime import date
from math import ceil
from restock_board.weekly_focus_source import offer_key


STATES = ("pending", "review", "tracking", "pool")


def as_date(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def build_weekly_queue(portfolio, picks, *, today, state="pending", page=1,
                       size=25, grades=(), shop=None, operator=None, team=None, search=None,
                       tagged_offers=None):
    state = "pool" if state == "blocked" else state
    if state not in (*STATES, "all") or page < 1 or not 1 <= size <= 100:
        raise ValueError("Invalid weekly queue filter")
    latest = {}
    for pick in picks:
        if as_date(pick["selected_on"]) > today:
            continue
        key = (str(pick["sid"]), pick["listing_asin"])
        if key not in latest or as_date(pick["selected_on"]) > as_date(latest[key]["selected_on"]):
            latest[key] = pick
    result = []
    selected_grades = set(grades)
    term = str(search or "").strip().casefold()
    for listing in portfolio:
        children = listing["children"]
        if tagged_offers is not None and not any(
                offer_key(dict(c, sid=listing["sid"])) in tagged_offers for c in children):
            continue
        
        if selected_grades and not any(r.get("grade") in selected_grades for r in children):
            continue
        if shop and shop != "all" and not any(r.get("shop") == shop for r in children):
            continue
        if operator and operator != "all" and listing.get("operator") != operator:
            continue
        if team and team != "all" and not any(r.get("team") == team for r in children):
            continue
        searchable = " ".join([listing["listingAsin"], *[
            str(r.get(k) or "") for r in children
            for k in ("asin", "sellerSku", "localSku", "name")]])
        if term and term not in searchable.casefold():
            continue
        pick = latest.get((str(listing["sid"]), listing["listingAsin"]))
        cycle = None
        queue_state = "pool"
        if pick:
            due = as_date(pick["due_on"])
            completed = pick.get("completed_on")
            if completed and as_date(completed) <= today:
                queue_state = "tracking" if today <= due else "pool"
            else:
                queue_state = "review" if today > due else "pending"
            cycle = dict(weekStart=str(pick["week_start"]),
                         selectedOn=str(pick["selected_on"]), dueOn=due.isoformat(),
                         completedOn=str(completed) if completed else None,
                         daysRemaining=max(0, (due - today).days + 1))
        result.append(dict(listing, queueState=queue_state, cycle=cycle,
                           focusEvidence=pick.get("evidence") if pick else None,
                           
                           canSave=False,
                           dataIncomplete=not listing.get("identityComplete")
                           or not listing.get("metrics", {}).get("salesComplete")))
    counts = {name: sum(r["queueState"] == name for r in result) for name in STATES}
    counts["all"] = len(result)
    filtered = [r for r in result if state == "all" or r["queueState"] == state]
    filtered.sort(key=lambda r: (
        STATES.index(r["queueState"]),
        (r.get("cycle") or {}).get("dueOn", "9999-12-31"),
        r.get("operator") or "", str(r["sid"]), r["listingAsin"]))
    scope_options = sorted({(str(c.get("shop") or ""), str(r.get("operator") or ""),
                            str(c.get("team") or ""))
                            for r in portfolio for c in r["children"]})
    return dict(items=filtered[(page - 1) * size:page * size], stateCounts=counts,
                scopeOptions=[dict(shop=s, operator=o, team=t) for s, o, t in scope_options],
                pagination=dict(page=page, size=size, total=len(filtered), pages=ceil(len(filtered) / size)),
                dimension="listing", asOfDate=today.isoformat())
