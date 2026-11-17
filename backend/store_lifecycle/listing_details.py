"""Current Listing catalog reader for an explicit, single-store cache refresh.

Columns and SID access path were verified in tmp/sl-source-metadata.json and
listing.queries.fetch_store_listings.  This module never opens a source
connection, writes records, or runs during GET/page rendering.
"""
import hashlib
import re

from listing.services.competitor_scraper import DOMAIN_BY_COUNTRY

from .identity_match import _DISPLAY_SITES
from .operating import as_date
from .sources import SNAPSHOT_SCOPES, _read


MAX_LISTING_ROWS = 50000
LISTING_SCOPE = SNAPSHOT_SCOPES["listing_count"][1]


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _product_url(profile, asin):
    if not asin or not re.fullmatch(r"[A-Z0-9]{10}", asin):
        return None
    
    sites = {
        _DISPLAY_SITES.get(str(getattr(profile, field, None) or "").strip().upper())
        for field in ("marketplace_id", "region")
    } - {None}
    domain = DOMAIN_BY_COUNTRY.get(next(iter(sites))) if len(sites) == 1 else None
    return f"https://www.{domain}/dp/{asin}" if domain else None


def read_listing_details(conn, profile, first, last):
    """Return one row per case-sensitive SKU, including parent offers.

    ``first``/``last`` belong to the shared refresh protocol; a current catalog
    is never date-filtered.  A listing date is not proof of first creation.
    Empty/incomplete/conflicting sources fail before a caller can replace its
    last successful cache.
    """
    if not profile.sid:
        raise ValueError("IDENTITY_UNBOUND")
    rows = _read(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */
        seller_sku, asin, parent_asin, local_sku, item_name, status, listing_date
        FROM listing WHERE sid=:sid AND (is_delete IS NULL OR is_delete IN ('0',''))
        LIMIT 50001""", {"sid": str(profile.sid)})
    if len(rows) > MAX_LISTING_ROWS:
        raise ValueError("SOURCE_ROW_LIMIT")
    if not rows:
        raise ValueError("NO_DATA")
    catalog = {}
    for row in rows:
        sku = row["seller_sku"]
        if not isinstance(sku, str) or not sku.strip():
            raise ValueError("OFFER_IDENTITY_MISSING")
        listed = as_date(row["listing_date"])
        item = {
            "seller_sku": sku,
            "asin": _text(row["asin"]),
            "parent_asin": _text(row["parent_asin"]),
            "local_sku": _text(row["local_sku"]),
            "item_name": _text(row["item_name"]),
            "status": _text(row["status"]),
            "listing_date": listed.isoformat() if listed else None,
            "product_url": _product_url(profile, _text(row["asin"])),
        }
        if sku in catalog and catalog[sku] != item:
            raise ValueError("LISTING_OFFER_CONFLICT")
        catalog[sku] = item
    records = [{"record_key": hashlib.sha256(sku.encode("utf-8")).hexdigest(),
                "record_date": None, "payload": catalog[sku]} for sku in sorted(catalog)]
    summary = {"listing_count": {
        "value": len(records), "quality": "OK", "coverage_status": "OBSERVED",
        "source": "listing", "scope": LISTING_SCOPE, "error_code": None,
        "source_as_of": None, "synced_at": None,
    }}
    return records, summary
