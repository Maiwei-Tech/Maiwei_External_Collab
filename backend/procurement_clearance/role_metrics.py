"""Nullable quantity totals for historical JSON snapshots (numbers or strings)."""
from decimal import Decimal, InvalidOperation


def quantity_total(values):
    total = Decimal(0)
    for value in values:
        try:
            parsed = Decimal(str(value).strip().replace(',', ''))
            if not parsed.is_finite() or parsed < 0:
                return None
        except (InvalidOperation, ValueError):
            return None
        total += parsed
    return int(total) if total == total.to_integral_value() else float(total)
