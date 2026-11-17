"""Only explicitly selected, non-PII order/product fields are persisted."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp_without_timezone")
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def money(value):
    if value is None:
        return None, None
    try:
        amount, currency = Decimal(str(value["amount"])), value["currencyCode"]
        if not amount.is_finite() or abs(amount) >= Decimal("1e14") or len(currency) != 3:
            raise ValueError("invalid_money")
        return amount, currency
    except (InvalidOperation, KeyError, TypeError):
        raise ValueError("invalid_money") from None


def count(value, *, optional=False):
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("invalid_quantity")
    return value


def normalize_order(raw, shop, now):
    if raw["salesChannel"]["marketplaceId"] != shop.marketplace_id:
        raise ValueError("unexpected_marketplace")
    programs = raw.get("programs", [])
    if not isinstance(programs, list) or not all(isinstance(p, str) for p in programs):
        raise ValueError("invalid_programs")
    if not isinstance(raw["orderItems"], list) or not raw["orderId"]:
        raise ValueError("invalid_order")
    total, currency = money((raw.get("proceeds") or {}).get("grandTotal"))
    fulfillment = raw.get("fulfillment") or {}
    order = dict(
        seller_id=shop.seller_id, marketplace_id=shop.marketplace_id,
        amazon_order_id=raw["orderId"], shop_name=shop.name, sid=shop.sid,
        purchased_at=timestamp(raw["createdTime"]), amazon_updated_at=timestamp(raw["lastUpdatedTime"]),
        is_business_order="AMAZON_BUSINESS" in programs,
        order_status=fulfillment.get("fulfillmentStatus"), fulfilled_by=fulfillment.get("fulfilledBy"),
        currency=currency, order_total=total, programs=programs, last_synced_at=now,
    )
    items, seen = [], set()
    for row in raw["orderItems"]:
        item_id, product = row["orderItemId"], row["product"]
        if not item_id or item_id in seen:
            raise ValueError("invalid_order_item_id")
        seen.add(item_id)
        amount, item_currency = money((row.get("proceeds") or {}).get("proceedsTotal"))
        fulfillment = row.get("fulfillment") or {}
        items.append(dict(
            amazon_order_item_id=item_id, asin=product.get("asin"), seller_sku=product.get("sellerSku"),
            title=product.get("title"), quantity_ordered=count(row["quantityOrdered"]),
            quantity_fulfilled=count(fulfillment.get("quantityFulfilled"), optional=True),
            quantity_unfulfilled=count(fulfillment.get("quantityUnfulfilled"), optional=True),
            currency=item_currency, item_total=amount, is_deleted=False, last_synced_at=now,
        ))
    return order, items
