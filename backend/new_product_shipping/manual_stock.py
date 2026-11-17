"""Operator-declared shipment quantities, kept separate from verified inventory."""
from collections import Counter

from fastapi import HTTPException


def allowed(row):
    return (row.get('planning_mode') == 'manual'
            and (row.get('status') in {'可发货', '无仓库可用库存', '仓库库存待核对'}
                 or row.get('is_combo') is True and row.get('status') in {'待子件到齐或成品入库', '组合子件来源待核对'})
            and all(row.get(field) for field in ('wid', 'msku', 'asin', 'fnsku'))
            and not row.get('listing_issue')
            and all(type(row.get(field)) is int and row[field] == 0
                    for field in ('pending_reserved', 'global_pending_reserved'))
            and row.get('cross_shop_pending_reserved', 0) == 0)


def attach(rows):
    for row in rows:
        row['manual_stock_allowed'] = allowed(row)


def apply(rows, selections, manual):
    indexed = {row['key']: row for row in rows}
    counts = Counter(choice.key for choice in selections)
    for choice in selections:
        if not choice.manual_stock:
            continue
        row = indexed.get(choice.key)
        if not manual or row is None or not allowed(row):
            raise HTTPException(409, '人工填报仅用于链接完整且无待处理占用的自主计划，请刷新核对商品及已有计划')
        same_product = sum(1 for selected in selections if (other := indexed.get(selected.key))
                           and (other['sid'], other['sku']) == (row['sid'], row['sku']))
        if counts[choice.key] != 1 or same_product != 1 or choice.transfer_source_sid:
            raise HTTPException(422, '人工填报商品请保留一行，并取消跨店调拨来源')
        row['manual_stock_record'] = dict(quantity=choice.quantity, system_available=row['available'],
                                        system_max_quantity=row['max_quantity'], system_status=row['status'])
        
        row['planned_manual_quantity'] = choice.quantity
        row['max_quantity'] = row['remaining'] = choice.quantity
        row['status'] = '可发货'
        row['allocation_note'] = '\n'.join(filter(None, [row.get('allocation_note'), notes([row])]))


def notes(rows):
    return '\n'.join(
        f"人工填报发货量：{row['sku']} · {row['shop']} · {row['warehouse']}，{record['quantity']}件；"
        f"系统仓库可用：{'未核实' if record['system_available'] is None else str(record['system_available']) + '件'}；"
        '人工填报库存未核实，待仓库确认实物、件数及标签，网站未修改库存。'
        for row in rows if (record := row.get('manual_stock_record')))
