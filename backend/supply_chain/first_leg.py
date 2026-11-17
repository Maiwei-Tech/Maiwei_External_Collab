"""寻源头程体积重规则；不改变独立毛利计算器或 FBA 尾程。"""
from decimal import Decimal


DEFAULT_FIRST_LEG_DIVISOR = Decimal("6000")
FIRST_LEG_DIVISORS = {
    "八稳": Decimal("6000"),
    "袋数": Decimal("6000"),
    "壹壹": Decimal("7000"),
    "鼎宸": Decimal("6000"),
    "易达": Decimal("6000"),
    "美邦": Decimal("6000"),
}
CARRIER_ALIASES = {"袋你飞": "袋数"}


def canonical_carrier(value: str | None) -> str | None:
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    carrier = value.strip()
    return CARRIER_ALIASES.get(carrier, carrier)


def first_leg_divisor(value: str | None) -> Decimal | None:
    carrier = canonical_carrier(value)
    if carrier == "":
        return DEFAULT_FIRST_LEG_DIVISOR
    return FIRST_LEG_DIVISORS.get(carrier)
