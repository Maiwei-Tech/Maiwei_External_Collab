"""Calendar purchase trends shared by the dashboard, exports and advice facts."""
from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def monthly_trend(rows, start, end, date_basis='order_time'):
    start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    months = []
    cursor = start.replace(day=1)
    while cursor <= end:
        last = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
        months.append({'month': cursor.strftime('%Y-%m'), 'complete': start <= cursor and last <= end,
                       'quantity': Decimal(0), 'amount': Decimal(0), 'orders': set(), 'missing_amount': False})
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    by_month = {m['month']: m for m in months}
    excluded = 0
    for row in rows:
        try:
            when = datetime.fromisoformat(str(row.get('order_time') or '').replace('Z', '+00:00')).date()
        except ValueError:
            excluded += 1
            continue
        quantity = number(row.get('quantity'))
        if not start <= when <= end or quantity is None or quantity <= 0:
            excluded += 1
            continue
        bucket = by_month[when.strftime('%Y-%m')]
        bucket['quantity'] += quantity
        amount = number(row.get('amount'))
        if amount is None:
            bucket['missing_amount'] = True
        else:
            bucket['amount'] += amount
        bucket['orders'].add(row['order_sn'])
    values = [dict(month=m['month'], complete=m['complete'], quantity=float(m['quantity']),
                   amount=None if m['missing_amount'] else float(m['amount']), order_count=len(m['orders'])) for m in months]
    complete = [m for m in values if m['complete']]
    comparison = None
    if date_basis == 'order_time' and len(complete) >= 2:
        previous, latest = complete[-2:]
        delta = latest['quantity'] - previous['quantity']
        comparison = {'previous_month': previous['month'], 'latest_month': latest['month'],
                      'previous_quantity': previous['quantity'], 'latest_quantity': latest['quantity'],
                      'delta': delta, 'growth_percent': delta / previous['quantity'] * 100 if previous['quantity'] else None,
                      'signal': 'new' if not previous['quantity'] and latest['quantity'] else
                                'up' if delta > 0 else 'down' if delta < 0 else 'flat'}
        baseline = complete[-3] if len(complete) >= 3 else None
        comparison['baseline_month'] = baseline['month'] if baseline else None
        comparison['baseline_quantity'] = baseline['quantity'] if baseline else None
        comparison['pattern'] = ('rebound' if baseline and delta > 0 and previous['quantity'] > 0 and latest['quantity'] < baseline['quantity']
                                 else 'consecutive_up' if baseline and baseline['quantity'] < previous['quantity'] < latest['quantity']
                                 else 'resumed' if baseline and baseline['quantity'] > 0 and not previous['quantity'] and latest['quantity'] > 0
                                 else comparison['signal'])
    return {'months': values, 'comparison': comparison, 'excluded_lines': excluded,
            'basis': '实际下单时间；仅比较窗口内最后两个完整自然月；数量为原采购单位。' if date_basis == 'order_time'
                     else '按创建时间选单后的实际下单月份分布，不代表完整月采购，暂不计算环比。'}
