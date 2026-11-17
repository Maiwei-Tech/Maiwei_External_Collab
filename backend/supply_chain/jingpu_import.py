"""精铺表格直录：按字段读取，保留原批次、共同子品及原生防重边界。"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import hashlib

from supply_chain.registration_gateway import Gateway, RegistrationError
from supply_chain.sku import sku_key

KEY = 'jingpu_api_direct'
CONFLICT = '重复SKU的资料或图片有冲突，请选择保留内容后再录入'
ALIASES = {
    'sku': '产品sku', 'SKU': '产品sku', 'product_name': '产品名称', '品名': '产品名称',
    'product_developer': '开发人', 'supplier_name': '供应商名称', 'purchase_remark': '采购注意事项',
    'category': '所属品类', 'product_price': '产品成本（¥）', 'purchase_freight': '采购物流费',
    'cg_product_length': '长(cm)', 'cg_product_width': '宽(cm)', 'cg_product_height': '高(cm)',
    'cg_product_net_weight': '产品净重(g)', '供应商链接': '供应商链接1',
}


def enabled(snapshot):
    return snapshot.get(KEY) == 1 and snapshot.get('entry_mode') == 'direct'


def batch_enabled(rows):
    return bool(rows) and all(row.get(KEY) == 1 for row in rows)


def infer_blocks(rows):
    """Only explicit 主图/子图 blocks establish cross-prefix membership; no blank-supplier guess."""
    parent, children, previous = None, [], None

    def finish():
        if not parent or not children:
            return
        req = parent['requirements']
        if req.get('产品类型') or req.get('组合明细'):
            return
        if not any(sku_key(r['sku']).startswith(sku_key(parent['sku']) + '-') for r in children):
            return
        skus = list(dict.fromkeys(r['sku'] for r in children))
        req.update(产品类型='组合', 组合明细=';'.join(s + '*1' for s in skus))
        parent['warnings'].append('按连续主SKU图片/子SKU图片行识别组合：' + '、'.join(skus) + '；确认录入前可修改组成和数量')

    for row in rows:
        if previous and (row.get('sheet_name') != previous.get('sheet_name') or row['row_number'] != previous['row_number'] + 1):
            finish()
            parent, children = None, []
        columns = {i['column'] for i in row.get('images', [])}
        if columns == {'产品图片'}:
            finish()
            req = row['requirements']
            parent = row if not req.get('供应商名称') and not req.get('供应商链接1') else None
            children = []
        elif parent and columns == {'子SKU图片'}:
            children.append(row)
        else:
            finish()
            parent, children = None, []
        previous = row
    finish()


def consolidate(rows):
    """Merge identical source evidence once, retaining all original rows and images."""
    from supply_chain.workbook_fields import IMAGE_COLUMNS, REFERENCE_COLUMNS
    by_sku = defaultdict(list)
    for row in rows:
        if row['sku']:
            by_sku[sku_key(row['sku'])].append(row)
    for matches in by_sku.values():
        if len(matches) == 1:
            continue
        def evidence(row):
            return (row['product_name'], {k:v for k,v in row['requirements'].items() if k not in IMAGE_COLUMNS | REFERENCE_COLUMNS},
                    [hashlib.sha256(i['content']).hexdigest() for i in row.get('images', [])])
        first = matches[0]
        if any(evidence(r) != evidence(first) for r in matches[1:]):
            for row in matches:
                row['errors'] = [e for e in row['errors'] if e != 'Duplicate SKU in workbook']
                row['errors'].append(CONFLICT)
            continue
        for row in matches:
            row['errors'] = [e for e in row['errors'] if e != 'Duplicate SKU in workbook']
            if row is not first:
                row['_result'] = {'status':'skipped', 'reason':f"相同共用子品已合并至第{first['excel_row_number']}行，未重复建档",
                                  'canonical_row':first['row_number']}
        first['warnings'].append('已合并完全相同的重复行：' + '、'.join(str(r['excel_row_number']) for r in matches))


def choose_duplicate(batch, row_number, version, user):
    from supply_chain import import_edit
    rows = deepcopy(batch.rows)
    if not batch_enabled(rows) or batch.status not in {'preview','partial'} or any(r.get('_result',{}).get('status') == 'created' for r in rows):
        raise ValueError('仅未确认的精铺直录批次可选择保留重复行')
    target = next((r for r in rows if r['row_number'] == row_number), None)
    if not target or target.get('_result') or target.get('_edit_version',1) != version:
        raise ValueError('资料已变化或该行已处理，请刷新后核对')
    matches = [r for r in rows if sku_key(r['sku']) == sku_key(target['sku']) and not r.get('_result')]
    if len(matches) < 2:
        raise ValueError('没有待选择的重复SKU行')
    original = [{'row':r['row_number'],'requirements':deepcopy(r['requirements']),
                 'image_asset_ids':r.get('image_asset_ids',[])} for r in matches]
    for row in matches:
        row['errors'] = [e for e in row['errors'] if e not in {CONFLICT,'Duplicate SKU in workbook'}]
        if row is not target:
            row['_merged_original_errors'] = row['errors']
            row['errors'] = []
            row['_result'] = {'status':'skipped','canonical_row':row_number,
                              'reason':f"已由运营选择保留第{target['excel_row_number']}行，本行未录入"}
    target.setdefault('_edits',[]).append({'actor_id':user.id,'at':datetime.now().isoformat(),
        'action':'choose_duplicate','kept_row':row_number,'original_rows':original})
    import_edit.clear_validation_errors(rows,user)
    import_edit.revalidate(rows,user)
    batch.rows = rows
    return rows


def statuses(skus):
    """Bounded native list reads; an incomplete response never proves absence."""
    result = dict.fromkeys(skus, 'unknown')
    unique = list(dict.fromkeys(s for s in skus if s))
    gateway = Gateway()
    for start in range(0, len(unique), 100):
        selected = unique[start:start + 100]
        try:
            reply = gateway.request('/erp/sc/routing/data/local_inventory/productList', {'offset':0,'length':100,'sku_list':selected})
            rows, total = reply.get('data'), reply.get('total')
            found = [sku_key(r.get('sku')) for r in rows] if isinstance(rows, list) and all(isinstance(r,dict) for r in rows) else []
            if (type(total) is not int or not isinstance(rows,list) or total != len(rows) or len(set(found)) != len(found)
                    or any(s not in {sku_key(v) for v in selected} for s in found) or any(not r.get('id') for r in rows)):
                continue
            result.update({s:'uploaded' if sku_key(s) in found else 'not_uploaded' for s in selected})
        except RegistrationError:
            continue
    return result


def has_supplier(snapshot):
    return bool(snapshot['candidate'].get('supplier_name'))


def validate(snapshot):
    from decimal import Decimal
    from listing.constants import is_puhuo_sku
    from supply_chain.registration_gateway import number
    if is_puhuo_sku(snapshot['sku']):
        raise RegistrationError('铺货SKU请使用标准录入入口，不能使用精铺直录规则', status='blocked')
    if not snapshot.get('developer') or len(snapshot.get('image_asset_ids', [])) > 10:
        raise RegistrationError('开发人缺失或商品图片超过10张', status='blocked')
    req, c = snapshot['requirements'], snapshot['candidate']
    if c.get('currency') != 'CNY':
        raise RegistrationError('领星采购成本须为人民币，请核对币种', status='blocked')
    if c.get('product_price') is not None:
        total = Decimal(str(c['product_price'])) + Decimal(str(c.get('purchase_freight') or 0))
        if number(c.get('price')) != number(total):
            raise RegistrationError('商品单价和采购运费合计不一致，请重新核对', status='blocked')
    if req.get('开发人') and str(req['开发人']).strip() != snapshot['developer']:
        raise RegistrationError('表格开发人与当前录入人不一致', status='blocked')
    if c.get('supplier_name') or c.get('url'):
        missing = [label for key,label in (('supplier_name','供应商名称'),('url','供应商链接1'),('product_price','产品成本（¥）')) if c.get(key) in (None,'')]
        if missing:
            raise RegistrationError('供应商报价资料需补充：' + '、'.join(missing), status='blocked')
