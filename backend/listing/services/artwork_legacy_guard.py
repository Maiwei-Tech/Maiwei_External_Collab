"""Keep legacy imports away from tasks controlled by the supervisor workflow."""
from __future__ import annotations

import json

from sqlalchemy import bindparam, text


def unmanaged_rows(conn, rows):
    """Lock current tasks before importing; pending estimates are protected too."""
    if not rows:
        return [], []
    skus = sorted({str(row["sku"]).strip() for row in rows if row.get("sku")})
    if not skus:
        return list(rows), []
    lock = " FOR UPDATE" if conn.dialect.name != "sqlite" else ""
    query = text("SELECT sku,source_json FROM listing_artwork_tasks "
                 "WHERE sku IN :skus ORDER BY sku" + lock).bindparams(bindparam("skus", expanding=True))
    protected = set()
    for row in conn.execute(query, {"skus": skus}).mappings():
        source = row["source_json"] or {}
        try:
            source = json.loads(source) if isinstance(source, str) else source
        except (ValueError, TypeError):
            
            protected.add(row["sku"])
            continue
        if isinstance(source, dict) and "artwork_estimate" in source:
            protected.add(row["sku"])
    return [row for row in rows if str(row.get("sku") or "").strip() not in protected], sorted(protected)
