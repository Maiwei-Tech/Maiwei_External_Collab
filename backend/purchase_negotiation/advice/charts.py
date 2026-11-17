"""Inline SKU charts derived only from the saved batch, without source reads."""
from ..trends import monthly_trend
from .facts import numeric, stamp


def chart_data(item, scope):
    def current(row):
        if row.get('supplier_id') is not None and item.get('supplier_id') is not None:
            return str(row['supplier_id']) == str(item['supplier_id'])
        return row.get('supplier') == item.get('supplier') and row.get('supplier') not in ('', None, '未填写')
    purchases = [e for e in item.get('evidence', []) if e['kind'] == 'purchase' and current(e)
                 and stamp(e.get('order_time')) and (numeric(e.get('quantity')) or 0) > 0]
    quantity = item.get('current_monthly_trend')
    if quantity is None and scope.get('start') and scope.get('end'):
        quantity = monthly_trend(purchases, scope['start'], scope['end'], scope.get('date_basis', 'order_time'))
    allowed = set(item.get('comparable_purchase_ids', []))
    prices = [{k: e.get(k) for k in ('id', 'order_sn', 'item_id', 'order_time', 'price', 'quantity', 'amount')}
              for e in purchases if e['id'] in allowed and (numeric(e.get('price')) or 0) > 0]
    prices.sort(key=lambda e: (stamp(e['order_time']), str(e['order_sn']), str(e['item_id'])))
    return {'quantity': quantity, 'prices': prices,
            'price_basis': '当前供方、最近成交对应的相同规格及税费口径；每点一条正价采购明细，使用已保存批次。'}
