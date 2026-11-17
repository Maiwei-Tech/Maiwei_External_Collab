"""Read-only monthly FX display; never supplies conversion fallbacks."""
from datetime import date
from decimal import Decimal, InvalidOperation

CURRENCIES = ("USD", "GBP", "AUD", "EUR", "CAD", "SEK", "PLN", "RON", "HUF")


def requested_months(start: str, end: str) -> list[str]:
    first, last = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    count = (last.year - first.year) * 12 + last.month - first.month + 1
    if first > last or count > 36:
        raise ValueError("请选择先后正确、最长36个月的日期范围")
    return [f"{(first.year * 12 + first.month - 1 + i) // 12:04d}-"
            f"{(first.year * 12 + first.month - 1 + i) % 12 + 1:02d}"
            for i in range(count)]


def display_rates(months: list[str], rows) -> dict:
    values = {}
    for row in rows:
        key = (f"{int(row['year']):04d}-{int(row['month']):02d}", row['currency_code'])
        pair = {}
        for target in ('cny', 'usd'):
            try:
                rate = Decimal(str(row.get('rate_to_' + target)))
                pair[target] = format(rate, 'f') if rate.is_finite() and rate > 0 else None
            except (InvalidOperation, ValueError):
                pair[target] = None
        
        values[key] = {} if key in values else pair
    return {"source": "本地月汇率", "months": [
        {"month": month,
         "rates": {code: values.get((month, code), {}).get('cny') for code in CURRENCIES},
         "ratesUsd": {code: values.get((month, code), {}).get('usd') for code in CURRENCIES}}
        for month in months
    ]}
