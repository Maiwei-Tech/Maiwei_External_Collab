"""Exact SKU enrichment and explicitly invoked, conflict-checked business writeback.

The caller owns Portal authorization and audit (including actor), approval and
retry status. Nothing here creates source records, purchases, jobs or workers.
"""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from sqlalchemy import text

from listing.db import get_db_engine
from supply_chain.sku import sku_key

_FS_FIELDS = (
    "sku", "product_name", "developer", "purchase_notes", "purchase_url", "supplier_url1",
    "supplier_name", "amazon_ref1", "amazon_ref2", "amazon_ref3", "competitor_asin",
    "unit_price", "unit_price_with_tax", "purchase_cost",
)
_MASTER_FIELDS = (
    "sku", "product_name", "developer", "main_image_url", "supplier_name",
    "package_length", "package_width", "package_height", "gross_weight",
)
_WRITABLE = {
    "fs_data": ("supplier_name", "supplier_url1", "purchase_url", "unit_price"),
    "listing_product_master": ("supplier_name", "package_length", "package_width", "package_height", "gross_weight"),
}
_MEASUREMENTS = {
    "package_length_cm": "package_length", "package_width_cm": "package_width",
    "package_height_cm": "package_height", "gross_weight_g": "gross_weight",
}
_NUMERIC_FIELDS = {"unit_price", *_MEASUREMENTS.values()}


class SourceUnavailable(RuntimeError):
    """Sanitized failure; an unavailable source must never become unmatched."""


def _sku(value) -> str:
    return sku_key(value)


def _decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _measurement(value):
    number = _decimal(value)
    if number is None or number <= 0 or number > Decimal("1e308"):
        return None
    return float(number) or None


def _price(value):
    number = _decimal(value)
    if number is None or number < 0 or number > Decimal("1e308"):
        return None
    return 0.0 if number == 0 else float(number) or None


def _snapshot(row, fields):
    if row is None:
        return None
    return {key: str(row[key]) if isinstance(row.get(key), Decimal) else row.get(key) for key in ("sku", *fields)}


def _read(connection, skus: list[str], *, locked=False):
    params = {f"sku{i}": sku for i, sku in enumerate(skus)}
    placeholders = ", ".join(":" + key for key in params)
    results = {}
    for table, fields in (("fs_data", _FS_FIELDS), ("listing_product_master", _MASTER_FIELDS)):
        
        sql = f"SELECT {', '.join(fields)} FROM {table} WHERE sku IN ({placeholders})"
        if locked:
            sql += " FOR UPDATE"
        rows = connection.execute(text(sql), params).mappings().all()
        matches = {}
        for row in rows:
            key = _sku(row["sku"])
            if key in skus:
                if key in matches:
                    raise SourceUnavailable("Product source contains ambiguous SKU records")
                matches[key] = dict(row)
        results[table] = matches
    return results


def fetch_products(skus: list[str]) -> dict[str, dict]:
    """Matched SKUs only, with a JSON-safe expected snapshot of writable fields.

    Result keys retain trimmed input spelling; source identities stay in expected.
    Master provides name/developer/supplier when present, fs_data is fallback.
    Invalid source dimensions remain in expected, but normalize to None for UI.
    """
    normalized = list(dict.fromkeys(value for sku in skus if (value := _sku(sku))))
    if not normalized:
        return {}
    try:
        with get_db_engine().connect() as connection:
            sources = _read(connection, normalized)
        result = {}
        for sku in normalized:
            fs = sources["fs_data"].get(sku)
            master = sources["listing_product_master"].get(sku)
            if fs is None and master is None:
                continue
            f, m = fs or {}, master or {}
            result[sku] = {
                "match_state": "matched", "product_name": m.get("product_name") or f.get("product_name") or "",
                "developer": m.get("developer") or f.get("developer") or "",
                "main_image_url": m.get("main_image_url"), "purchase_notes": f.get("purchase_notes"),
                "supplier_name": m.get("supplier_name") or f.get("supplier_name"),
                "supplier_url": f.get("supplier_url1"), "purchase_url": f.get("purchase_url"),
                "competitor_asin": f.get("competitor_asin"),
                "amazon_refs": [f[key] for key in ("amazon_ref1", "amazon_ref2", "amazon_ref3") if f.get(key)],
                **{key: _price(f.get(key)) for key in ("unit_price", "unit_price_with_tax", "purchase_cost")},
                **{key: _measurement(m.get(column)) for key, column in _MEASUREMENTS.items()},
                "expected": {"fs_data": _snapshot(fs, _WRITABLE["fs_data"]),
                             "listing_product_master": _snapshot(master, _WRITABLE["listing_product_master"])},
            }
        return {str(sku).strip(): result[_sku(sku)] for sku in skus if _sku(sku) in result}
    except Exception:
        raise SourceUnavailable("Product source is temporarily unavailable") from None


def fetch_lingxing_status(skus: list[str]) -> dict[str, str]:
    """Current registration in listing's productList mirror, not local master/fs_data.

    One read-only batch; no cached negative results or writes to import snapshots.
    Uses the shared listing engine's bounded pool/connect/socket timeouts.
    """
    normalized = list(dict.fromkeys(value for sku in skus if (value := _sku(sku))))
    if not normalized:
        return {}
    params = {f"sku{i}": sku for i, sku in enumerate(normalized)}
    placeholders = ", ".join(":" + key for key in params)
    try:
        with get_db_engine().connect() as connection:
            rows = connection.execute(text(
                f"SELECT sku FROM productList WHERE UPPER(TRIM(sku)) IN ({placeholders})"
            ), params).mappings().all()
        
        matched = {_sku(row["sku"]) for row in rows}
        return {str(sku).strip(): "uploaded" if _sku(sku) in matched else "not_uploaded" for sku in skus if _sku(sku)}
    except Exception:
        return {str(sku).strip(): "unknown" for sku in skus if _sku(sku)}


def _same(column, current, expected):
    if column in _NUMERIC_FIELDS:
        first, second = _decimal(current), _decimal(expected)
        if first is not None and second is not None:
            return first == second
    return current == expected


def _desired(candidate: Mapping):
    values = {"fs_data": {}, "listing_product_master": {}}
    name = candidate.get("supplier_name")
    if isinstance(name, str) and name.strip():
        for table in values:
            values[table]["supplier_name"] = name.strip()
    url = candidate.get("url")
    if isinstance(url, str) and url.strip():
        values["fs_data"].update(supplier_url1=url.strip(), purchase_url=url.strip())
    for key, column in (("price", "unit_price"), *_MEASUREMENTS.items()):
        value = candidate.get(key)
        if value is None or value == "":
            continue
        number = _decimal(value)
        if number is None or number <= 0 or number > Decimal("1e12") or number.adjusted() < -308:
            raise ValueError("Invalid candidate numeric value")
        if key == "price" and str(candidate.get("currency") or "").upper() != "CNY":
            raise ValueError("Source price requires CNY; no implicit currency conversion")
        table = "fs_data" if key == "price" else "listing_product_master"
        values[table][column] = format(number.normalize(), "f")
    if not any(values.values()):
        raise ValueError("No approved source values to write")
    return values


def writeback(sku, candidate, expected, actor) -> dict:
    """Lock both source records and CAS only approved, nonempty allowed fields.

    Pass fetch_products()[sku]['expected'] unchanged (trusted server snapshot).
    Missing fields never clear source values. CNY price writes unit_price only.
    Record presence changes conflict; already-desired values are retry-safe.
    Success includes expected with the stored values; persist it only after
    success, so a revoked/reapproved quote compares against the last writeback.
    actor is accepted for the caller's audit contract, not written to source.
    """
    normalized = _sku(sku)
    if not normalized:
        return {"status": "unmatched", "message": "Product SKU has no source record"}
    try:
        desired = _desired(candidate)
    except (ValueError, TypeError, AttributeError):
        return {"status": "conflict", "message": "Approved candidate contains invalid or unsupported source values"}
    try:
        with get_db_engine().begin() as connection:
            sources = _read(connection, [normalized], locked=True)
            current = {table: sources[table].get(normalized) for table in _WRITABLE}
            if all(row is None for row in current.values()):
                return {"status": "unmatched", "message": "Product SKU has no source record"}
            updates = {}
            for table, fields in _WRITABLE.items():
                if not isinstance(expected, Mapping) or table not in expected:
                    return {"status": "conflict", "message": "Source snapshot is missing; refresh before retrying"}
                row, previous = current[table], expected[table]
                if (row is None) != (previous is None):
                    return {"status": "conflict", "message": "Source records changed since import"}
                if row is None:
                    continue
                if not isinstance(previous, Mapping) or _sku(previous.get("sku")) != normalized or any(key not in previous for key in fields):
                    return {"status": "conflict", "message": "Source snapshot is incomplete or belongs to another SKU"}
                for field in fields:
                    if not _same(field, row[field], previous[field]) and not (
                        field in desired[table] and _same(field, row[field], desired[table][field])
                    ):
                        return {"status": "conflict", "message": "Source values changed since import; review before retrying"}
                updates[table] = {field: value for field, value in desired[table].items() if not _same(field, row[field], value)}
            
            for table, values in updates.items():
                if values:
                    assignments = ", ".join(f"{field} = :{field}" for field in values)
                    connection.execute(text(f"UPDATE {table} SET {assignments} WHERE sku = :sku"),
                                       {**values, "sku": current[table]["sku"]})
            if any(updates.values()):
                
                stored = _read(connection, [normalized], locked=True)
                current = {table: stored[table].get(normalized) for table in _WRITABLE}
            latest = {table: _snapshot(current[table], fields) for table, fields in _WRITABLE.items()}
        return {"status": "success", "message": "Approved supplier values synchronized", "expected": latest}
    except Exception:
        raise SourceUnavailable("Product source writeback is temporarily unavailable") from None
