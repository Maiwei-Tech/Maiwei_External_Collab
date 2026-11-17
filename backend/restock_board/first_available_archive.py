"""Read preserved first-stock facts after raw FBA history retention.

No DDL or writes on a request path. Callers must supply authorized identities.
Only an absent archive in an environment not yet migrated permits a fallback;
permission, connectivity and malformed-schema errors must remain visible.
"""
from datetime import date, datetime, time

from sqlalchemy import text

TABLE = "fba_first_available_archive"
DATE_COLUMNS = (
    "first_available_at", "first_available_unsigned_at",
    "first_total_positive_at", "first_total_zero_at", "first_fba_positive_at",
)


def load_first_available_archive(conn, *, sids=None, offers=None, skus=None, asof_date=None):
    """Return archive rows for one explicit scope, with original identities.

    offers accepts (sid, asin) or (sid, asin, msku). Date facts beyond asof_date
    become None independently; future positive inventory must not leak into an
    earlier assessment just because another archived fact already existed then.
    """
    scopes = [("sid", sids), ("offer", offers), ("sku", skus)]
    selected = [(kind, values) for kind, values in scopes if values is not None]
    if len(selected) != 1:
        raise ValueError("Exactly one archive identity scope is required")
    kind, values = selected[0]
    identities = []
    for value in values:
        identity = tuple(value) if kind == "offer" else (value,)
        if kind == "offer" and len(identity) not in (2, 3):
            raise ValueError("Archive offer identity requires sid, asin and optional msku")
        identity = tuple("" if v is None else str(v) for v in identity)
        if all(identity) and identity not in identities:
            identities.append(identity)
    cutoff = asof_date
    if cutoff is not None and not isinstance(cutoff, datetime):
        day = cutoff if isinstance(cutoff, date) else date.fromisoformat(str(cutoff)[:10])
        cutoff = datetime.combine(day, time.max)
    rows = []
    for offset in range(0, len(identities), 200):
        predicates, offer_queries, params = [], [], {}
        for index, identity in enumerate(identities[offset:offset + 200]):
            columns = ("sid", "asin", "msku")[:len(identity)] if kind == "offer" else (kind,)
            parts = []
            for column, value in zip(columns, identity):
                name = f"archive_{column}_{index}"
                params[name] = value
                parts.append(f"{column} = :{name}")
            predicates.append("(" + " AND ".join(parts) + ")")
            if kind == "offer":
                
                
                requested = [f":archive_{column}_{index} AS requested_{column}" for column in columns]
                offer_queries.append(
                    f"SELECT {', '.join(requested)}, sid, asin, msku, sku, {', '.join(DATE_COLUMNS)} "
                    f"FROM {TABLE} WHERE " + " AND ".join(parts)
                )
        if kind == "offer":
            if len({len(identity) for identity in identities}) != 1:
                raise ValueError("Archive offer identities must have equal lengths")
            sql = " UNION ALL ".join(offer_queries)
        else:
            sql = f"SELECT sid, asin, msku, sku, {', '.join(DATE_COLUMNS)} FROM {TABLE} WHERE " + " OR ".join(predicates)
        try:
            found = conn.execute(text(sql), params).mappings().all()
        except Exception as exc:
            original = getattr(exc, "orig", exc)
            args = getattr(original, "args", ())
            if args and args[0] == 1146 and TABLE in str(original):
                return []
            raise
        for found_row in found:
            row = dict(found_row)
            for field in DATE_COLUMNS:
                stamp = row.get(field)
                if stamp is not None and not isinstance(stamp, datetime):
                    stamp = datetime.fromisoformat(str(stamp))
                row[field] = None if stamp is not None and cutoff is not None and stamp > cutoff else stamp
            rows.append(row)
    return rows
