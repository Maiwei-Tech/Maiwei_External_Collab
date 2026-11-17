"""SKU comparison only; never use the comparison key as a product identifier."""


def sku_key(value):
    return str(value).strip().upper() if value is not None else ""
