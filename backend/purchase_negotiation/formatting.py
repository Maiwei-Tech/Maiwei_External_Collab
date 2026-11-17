"""Display numbers without changing stored facts or calculation precision."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext


def display_number(value, missing='—'):
    if value is None:
        return missing
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return missing
        if number == number.to_integral_value():
            return f'{abs(number) if number == 0 else number:,.0f}'
        with localcontext() as context:
            context.prec = max(28, len(number.as_tuple().digits) + abs(number.adjusted()) + 3)
            rounded = number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return f'{abs(rounded) if rounded == 0 else rounded:,.2f}'
    except (ValueError, TypeError, InvalidOperation):
        return missing
