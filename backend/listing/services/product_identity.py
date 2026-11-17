"""Read guards for products explicitly reconciled against Lingxing OpenAPI.

Unverified historical products keep their existing behaviour. Verification is
stored separately from workflow state so hiding a product never erases history.
"""
from __future__ import annotations

KEY = "lingxing_verification"


def visible_sql(alias: str = "m") -> str:
    return (f"COALESCE(JSON_UNQUOTE(JSON_EXTRACT({alias}.source_json, "
            f"'$.{KEY}.state')), 'unverified') NOT IN ('missing', 'conflict')")


def identity_sql(product_alias: str = "p", master_alias: str = "m") -> str:
    """A verified ID never falls back to another product with the same SKU."""
    return (
        f"(JSON_EXTRACT({master_alias}.source_json, '$.{KEY}') IS NULL OR ("
        f"{visible_sql(master_alias)} AND "
        f"{product_alias}.id = CAST(JSON_UNQUOTE(JSON_EXTRACT({master_alias}.source_json, "
        f"'$.{KEY}.product_id')) AS UNSIGNED) AND "
        f"BINARY {product_alias}.sku = BINARY {master_alias}.sku))"
    )


def picked_id_sql(sku_expr: str, fallback: str) -> str:
    
    return (
        f"COALESCE((SELECT CAST(JSON_UNQUOTE(JSON_EXTRACT(identity_master.source_json, "
        f"'$.{KEY}.product_id')) AS UNSIGNED) FROM listing_product_master identity_master "
        f"WHERE identity_master.sku = {sku_expr} LIMIT 1), {fallback})"
    )
