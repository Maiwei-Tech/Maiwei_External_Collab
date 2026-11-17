"""Same-store parent identity and honest Listing metric aggregation."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation


def parent_identity_map(rows):
    """Conflicting parents (including blank vs populated) are not inferred."""
    parents = defaultdict(set)
    for row in rows:
        sid = str(row.get("sid") or "").strip()
        asin = str(row.get("asin") or "").strip().upper()
        if not sid or sid == "0" or not asin:
            continue
        parent = str(row.get("parent_asin") or "").strip().upper()
        parents[(sid, asin)].add(parent or asin)
    return {key: next(iter(values)) for key, values in parents.items()
            if len(values) == 1 and next(iter(values)) != key[1]}


def aggregate_listing_metrics(children, *, parent_rank=None):
    """Aggregate already ACL-scoped offers; never add/average child BSR ranks.

    Duplicate offers are rejected, rather than choosing whichever copy arrives last.
    Sales must share a window. Missing metrics remain missing, not partial totals.
    Parent rank is a separately verified fact, never inferred from children.
    """
    rows = list(children)
    identities = [(str(r.get("sid") or "").strip(),
                   str(r.get("asin") or "").strip().upper(),
                   str(r.get("sellerSku") or "").strip().casefold()) for r in rows]
    if not rows or any(not all(key) for key in identities):
        raise ValueError("Listing children require complete offer identities")
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate Listing offer")
    if len({key[0] for key in identities}) != 1:
        raise ValueError("Cannot aggregate across stores")
    windows = {(r.get("salesStart"), r.get("salesEnd")) for r in rows}
    same_window = len(windows) == 1 and all(next(iter(windows)))
    values = []
    for row in rows:
        try:
            value = Decimal(str(row.get("sales30d")))
            values.append(value if value.is_finite() and value >= 0 else None)
        except InvalidOperation:
            values.append(None)
    complete = bool(same_window and all(v is not None for v in values))
    return {
        "childCount": len(rows),
        "sales30d": float(sum(values)) if complete else None,
        "salesComplete": complete,
        "salesStart": rows[0].get("salesStart") if same_window else None,
        "salesEnd": rows[0].get("salesEnd") if same_window else None,
        "rank": parent_rank,
        "rankSource": "parent" if parent_rank is not None else "unavailable",
    }
