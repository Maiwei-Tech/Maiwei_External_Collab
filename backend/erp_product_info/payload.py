"""Pure product validation shared by the producer and stock-query reader."""
from decimal import Decimal, InvalidOperation


class ProductPayloadError(ValueError):
    """Invalid or incomplete product data; messages contain no source values."""


def _integer(value, *, positive=False, optional=False):
    if optional and value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ProductPayloadError("invalid_integer")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ProductPayloadError("invalid_integer") from None
    if not number.is_finite() or number != number.to_integral_value():
        raise ProductPayloadError("invalid_integer")
    if positive and number <= 0:
        raise ProductPayloadError("invalid_integer")
    if abs(number) > 9223372036854775807:
        raise ProductPayloadError("invalid_integer")
    return int(number)


def _sku(value):
    if not isinstance(value, str):
        raise ProductPayloadError("invalid_sku")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 64 or any(ord(char) < 32 for char in cleaned):
        raise ProductPayloadError("invalid_sku")
    return cleaned


def normalize_product(product, expected_sku):
    """Return the complete canonical recipe; never infer an absent combo flag."""
    if not isinstance(product, dict):
        raise ProductPayloadError("invalid_product")
    sku = _sku(product.get("sku"))
    if sku != _sku(expected_sku):
        raise ProductPayloadError("unexpected_sku")
    combo = _integer(product.get("is_combo"))
    if combo not in (0, 1):
        raise ProductPayloadError("invalid_combo_flag")
    parts = []
    if combo:
        source = product.get("combo_product_list")
        if not isinstance(source, list) or not source:
            raise ProductPayloadError("incomplete_recipe")
        seen = set()
        for item in source:
            if not isinstance(item, dict):
                raise ProductPayloadError("invalid_child")
            child = _sku(item.get("sku"))
            if child == sku or child in seen:
                raise ProductPayloadError("duplicate_or_recursive_child")
            seen.add(child)
            part = {"sku": child, "quantity": _integer(item.get("quantity"), positive=True)}
            product_id = _integer(item.get("product_id"), positive=True, optional=True)
            if product_id is not None:
                part["product_id"] = product_id
            parts.append(part)
    return {"sku": sku, "id": _integer(product.get("id"), positive=True, optional=True),
            "is_combo": combo, "combo_product_list": parts}
