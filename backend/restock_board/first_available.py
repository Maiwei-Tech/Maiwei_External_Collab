"""Read-only first Amazon-sellable evidence for server-resolved offers."""
from datetime import date, datetime, time
from collections import OrderedDict
from threading import Lock
from time import monotonic

from sqlalchemy import text

from restock_board.first_available_archive import load_first_available_archive

_QUEUE_CACHE = OrderedDict()
_QUEUE_CACHE_LOCK = Lock()
_QUEUE_CACHE_TTL = 300
_QUEUE_CACHE_LIMIT = 8192


def first_available_key(target):
    return (
        str(target.get("sid") or "").strip(),
        str(target.get("asin") or "").strip().casefold(),
        str(target.get("seller_sku") or "").strip().casefold(),
    )


def fetch_first_available_dates(conn, targets, *, as_of_date=None, use_cache=False):
    """Return {(sid, asin.casefold(), seller_sku.casefold()): datetime}.

    Callers must resolve and authorize offers before calling. Mutable local SKU,
    listing creation dates and another offer's inventory never establish launch.
    Missing evidence has no key; query errors propagate instead of becoming zero.
    """
    now = datetime.now()
    if as_of_date is None:
        cutoff = now
    elif isinstance(as_of_date, datetime):
        cutoff = min(as_of_date, now)
    else:
        day = as_of_date if isinstance(as_of_date, date) else date.fromisoformat(str(as_of_date)[:10])
        cutoff = min(datetime.combine(day, time.max), now)

    unique = {}
    for target in targets:
        key = first_available_key(target)
        if all(key):
            unique.setdefault(key, target)
    result = {}
    
    
    
    scope = (getattr(conn, "engine", conn),
             as_of_date if isinstance(as_of_date, datetime) else cutoff.date())
    entries = []
    with _QUEUE_CACHE_LOCK:
        for key, target in unique.items():
            cached = _QUEUE_CACHE.get((*scope, key)) if use_cache else None
            if cached and monotonic() - cached[0] < _QUEUE_CACHE_TTL:
                if cached[1] is not None and cached[1] <= cutoff:
                    result[key] = cached[1]
            else:
                entries.append((key, target))
    for offset in range(0, len(entries), 200):
        params = {}
        lookups = []
        batch = entries[offset:offset + 200]
        allowed = {key for key, _ in batch}
        archived = load_first_available_archive(
            conn, offers=[key for key, _ in batch], asof_date=cutoff,
        )
        for row in archived:
            key = first_available_key({
                "sid": row.get("requested_sid", row.get("sid")),
                "asin": row.get("requested_asin", row.get("asin")),
                "seller_sku": row.get("requested_msku", row.get("msku")),
            })
            stamp = row.get("first_available_at")
            if key in allowed and stamp is not None and stamp <= cutoff:
                result[key] = min(result.get(key, stamp), stamp)
        for index, (key, target) in enumerate(batch):
            params[f"first_sid{index}"] = key[0]  
            params[f"first_asin{index}"] = str(target["asin"]).strip()
            params[f"first_seller{index}"] = str(target["seller_sku"]).strip()
            
            
            params[f"first_cutoff{index}"] = result.get(key, cutoff)
            lookups.append(f"""
                SELECT :first_sid{index} AS sid, :first_asin{index} AS asin,
                       :first_seller{index} AS seller_sku,
                       (SELECT fh.`time` FROM fba_history fh
                        WHERE fh.sid = :first_sid{index} AND fh.asin = :first_asin{index}
                          AND fh.msku = :first_seller{index}
                          AND fh.`time` IS NOT NULL AND fh.`time` <= :first_cutoff{index}
                          AND COALESCE(CAST(NULLIF(TRIM(fh.fba_available), '') AS SIGNED), 0) > 0
                        ORDER BY fh.`time` LIMIT 1) AS first_available
            """)
        for row in conn.execute(text(" UNION ALL ".join(lookups)), params).mappings().all():
            key = first_available_key(row)
            stamp = row.get("first_available")
            if stamp is not None and not isinstance(stamp, datetime):
                try:
                    stamp = datetime.fromisoformat(str(stamp))
                except (TypeError, ValueError):
                    continue
            if key in allowed and stamp is not None and stamp <= cutoff:
                result[key] = min(result.get(key, stamp), stamp)
        if use_cache:
            with _QUEUE_CACHE_LOCK:
                for key in allowed:
                    cache_key = (*scope, key)
                    _QUEUE_CACHE[cache_key] = (monotonic(), result.get(key))
                    _QUEUE_CACHE.move_to_end(cache_key)
                while len(_QUEUE_CACHE) > _QUEUE_CACHE_LIMIT:
                    _QUEUE_CACHE.popitem(last=False)
    return result
