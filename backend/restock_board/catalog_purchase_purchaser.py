"""Use the current product's Lingxing purchaser UID, never a Portal user ID."""
from fastapi import HTTPException


PRODUCT_PATH = '/erp/sc/routing/data/local_inventory/productList'


def read_purchaser_snapshot(post, items):
    wanted = {item.local_sku: item.product_id for item in items}
    response = post(PRODUCT_PATH, {'offset': 0, 'length': 100, 'sku_list': list(wanted)})
    rows = response.get('data') if isinstance(response, dict) else None
    if (not isinstance(response, dict) or type(response.get('code')) is bool
            or response.get('code') not in (0, '0') or not isinstance(rows, list)
            or type(response.get('total')) is not int or response['total'] != len(rows)):
        raise HTTPException(503, '领星产品采购员资料未读取完整，请重新核对')
    result = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get('sku') not in wanted or row['sku'] in result
                or type(row.get('id')) is not int or row['id'] != wanted[row['sku']]):
            raise HTTPException(409, '领星产品ID或SKU已变化，请重新核对采购员')
        sku, value = row['sku'], row.get('cg_opt_uid')
        name = str(row.get('cg_opt_username') or '').strip()
        if value in (None, '', 0, '0') and type(value) is not bool:
            if name and name != '-':
                raise HTTPException(409, f'SKU {sku} 已有采购员姓名但缺少领星采购员ID，请先核实产品管理资料')
            result[sku] = {'uid': None, 'name': ''}
        elif type(value) is bool or not str(value).isdigit() or int(value) <= 0:
            raise HTTPException(409, f'SKU {sku} 的领星采购员ID异常，请先核实产品管理资料')
        else:
            result[sku] = {'uid': int(value), 'name': name if name != '-' else ''}
    if set(result) != set(wanted):
        raise HTTPException(503, '部分商品的领星产品采购员资料缺失，请重新核对')
    return result


def read_purchasers(post, items):
    return {sku: value['uid'] for sku, value in read_purchaser_snapshot(post, items).items()}
