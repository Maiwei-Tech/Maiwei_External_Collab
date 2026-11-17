"""Read-only explanations of the original invoice, separate from accounting totals."""
import hashlib
import io
import zipfile
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.utils.cell import range_boundaries

from warehouse_fees.parser import split_owner, text


SPECS = {
    '采购单-单品': dict(kind='qc', sku=6, qty=8, amount=16, doc=0, date=4, wh=1, group=11, owner=10, po=5, name=7, new=9, grade=14, rate=15),
    '采购单-组合品': dict(kind='qc', sku=4, qty=5, amount=18, doc=0, date=7, wh=1, group=11, owner=10, new=12, grade=16, rate=17),
    '拆货单': dict(kind='unpack', sku=2, qty=4, date=1, group=0, note=3),
    '借货单': dict(kind='borrow', sku=3, qty=6, amount=7, date=0, group=2, owner=1, note=4),
    '延长在仓时间单': dict(kind='storage', sku=1, qty=8, amount=9, wh=2, group=4, name=0, product=3),
    '来货异常': dict(kind='abnormal', sku=3, qty=10, amount=13, date=0, group=14, owner=8, po=5, note=4),
    '发货出库': dict(kind='shipping', sku=8, qty=12, amount=13, doc=0, date=5, wh=1, group=14, name=7, shop=9, shipment=11),
    'EMAG发货单': dict(kind='shipping', sku=6, qty=8, amount=9, doc=0, date=4, wh=1, name=7, note=5),
    '寄样出库': dict(kind='sample', sku=1, qty=2, date=0, group=3, note=4),
    '弃置出库': dict(kind='disposal', sku=5, qty=6, doc=1, date=0, group=4, owner=3, note=2),
}


def number(value):
    if value is None or isinstance(value, bool) or str(value).strip() == '':
        return None
    try:
        result = Decimal(str(value).replace(',', ''))
        return result if result.is_finite() and abs(result) < Decimal('1e18') else None
    except InvalidOperation:
        return None


def money(value):
    return str(value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) if value is not None else None


def sku_text(value, cell_format=''):
    value_text = text(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value_text = str(int(value)) if value == int(value) else value_text
        if cell_format and set(cell_format) == {'0'}:
            value_text = value_text.zfill(len(cell_format))
    return value_text


def read(content):
    """Expand only actual merged cells, retaining the exact source row and values."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 150 * 1024 * 1024:
            raise ValueError('原文件解压后超过150MB')
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        book_xml = ET.fromstring(archive.read('xl/workbook.xml'))
        rels = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        targets = {r.attrib['Id']: r.attrib['Target'] for r in rels}
        merges = {}
        for s in book_xml.findall('s:sheets/s:sheet', ns):
            if s.attrib['name'] not in SPECS:
                continue
            rid = s.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
            target = targets[rid]
            path = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            root = ET.fromstring(archive.read(path))
            merges[s.attrib['name']] = [range_boundaries(m.attrib['ref']) for m in root.findall('s:mergeCells/s:mergeCell', ns)]
    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    result, warnings, budget = [], [], 0
    try:
        for name, spec in SPECS.items():
            if name not in book.sheetnames:
                continue
            sheet = book[name]
            rows = list(sheet.iter_rows())
            budget += sum(len(r) for r in rows)
            if len(rows) > 150000 or budget > 3000000:
                raise ValueError('业务明细超过解析上限')
            
            if not rows or spec['sku'] >= len(rows[0]) or 'sku' not in text(rows[0][spec['sku']].value).casefold():
                warnings.append(name + '表头不匹配，未解析作业明细')
                continue
            inherited = {}
            for left, top, right, bottom in merges.get(name, []):
                if top < 2 or right > 17 or bottom > len(rows):
                    continue
                
                
                for col in range(left, right + 1):
                    if col - 1 not in {spec.get(k) for k in ('doc', 'date', 'wh', 'group', 'owner', 'po', 'shop', 'shipment')}:
                        continue
                    for row in range(top, bottom + 1):
                        inherited[row, col] = rows[top - 1][left - 1].value
            for row_no, cells in enumerate(rows[1:], 2):
                if spec['sku'] >= len(cells) or cells[spec['sku']].value is None:
                    continue
                def get(key):
                    pos = spec.get(key)
                    if pos is None or pos >= len(cells):
                        return None
                    value = cells[pos].value
                    return inherited.get((row_no, pos + 1)) if value is None else value
                sku = sku_text(get('sku'), cells[spec['sku']].number_format)
                if not sku or sku in {'合计', '总计', 'SKU', 'sku'}:
                    continue
                group, historical_owner = split_owner(get('group'))
                q, amount = number(get('qty')), number(get('amount'))
                raw = [text(c.value) if c.value is not None else None for c in cells]
                record = dict(sku=sku, feeType=spec['kind'], sheet=name, sourceRow=row_no,
                              quantity=money(q), amount=money(amount),
                              unitAmount=money(amount / q) if amount is not None and q is not None and q > 0 else None,
                              documentNo=text(get('doc')), purchaseOrder=text(get('po')),
                              businessDate=text(get('date')), warehouse=text(get('wh')),
                              group=group, owner=historical_owner or text(get('owner')),
                              responsiblePerson=text(get('owner')),
                              productName=text(get('name')), productType=text(get('product')),
                              newProduct=text(get('new')), grade=text(get('grade')),
                              quotedRate=money(number(get('rate'))), shop=text(get('shop')),
                              shipment=text(get('shipment')), note=text(get('note')), values=raw)
                if name == '采购单-组合品':
                    
                    
                    children = []
                    end = next((bottom for left, top, right, bottom in merges.get(name, []) if left <= 5 <= right and top == row_no), row_no)
                    for child_cells in rows[row_no - 1:end]:
                        if len(child_cells) > 9 and (child_cells[8].value is not None or child_cells[9].value is not None):
                            children.append([text(child_cells[8].value), text(child_cells[9].value)])
                    record['childrenRaw'] = children
                result.append(record)
    finally:
        book.close()
    return result, warnings


@lru_cache(maxsize=4)
def cached_read(identity, digest, content):
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError('原文件校验失败')
    return read(content)


def summarize(activities, accounting):
    """Compare like-for-like quantities and amounts; never sum different operations."""
    evidence = defaultdict(list)
    accounting = {(('', '', *key) if len(key) == 2 else key): value for key, value in accounting.items()}
    for row in activities:
        evidence[row.get('month', ''), row.get('project', ''), row['feeType'], row['sku']].append(row)
    issues, comparisons = [], []
    for key in sorted(set(evidence) | set(accounting)):
        rows = evidence.get(key, [])
        q_values = [number(r['quantity']) for r in rows if number(r['quantity']) is not None]
        a_values = [number(r['amount']) for r in rows if number(r['amount']) is not None]
        q, amount = sum(q_values, Decimal(0)), sum(a_values, Decimal(0))
        source_q, source_a = accounting.get(key, (None, None))
        quantity_diff = q - source_q if rows and len(q_values) == len(rows) and source_q is not None else None
        amount_diff = amount - source_a if rows and len(a_values) == len(rows) and source_a is not None else None
        if not rows:
            status = '缺少业务明细'
        elif len(a_values) != len(rows):
            status = '明细未提供费用，不分摊'
        elif len(q_values) != len(rows):
            status = '明细未提供完整数量'
        elif amount_diff not in (None, Decimal(0)) or quantity_diff not in (None, Decimal(0)):
            status = '汇总与明细有差异'
        else:
            status = '已核对' if key in accounting else '明细不在核算表中'
        item = dict(month=key[0], project=key[1], feeType=key[2], sku=key[3], quantity=money(source_q), amount=money(source_a),
                    evidenceQuantity=money(q) if q_values else None, evidenceAmount=money(amount) if a_values else None,
                    quantityDifference=money(quantity_diff), amountDifference=money(amount_diff), status=status)
        comparisons.append(item)
        if status != '已核对':
            issues.append(item)
    
    groups = {}
    for row in activities:
        key = (row['group'] or '未提供组别', row['owner'], row['feeType'], row['sheet'], row['newProduct'], row['grade'], row['productType'], row['warehouse'], row.get('month', ''), row.get('project', ''))
        item = groups.setdefault(key, dict(group=key[0], owner=key[1], feeType=key[2], sheet=key[3],
                                          newProduct=key[4], grade=key[5], productType=key[6], warehouse=key[7], month=key[8], project=key[9], quantity=Decimal(0), amount=Decimal(0), missingAmounts=0, missingQuantities=0, ownerBasis=row.get('ownerBasis', '原文件')))
        if item['ownerBasis'] != row.get('ownerBasis', '原文件'):
            item['ownerBasis'] = '原文件及数据库补充'
        item['quantity'] += number(row['quantity']) or Decimal(0)
        if row['quantity'] is None:
            item['missingQuantities'] += 1
        if row['amount'] is None:
            item['missingAmounts'] += 1
        else:
            item['amount'] += number(row['amount'])
    for item in groups.values():
        item['unitAmount'] = money(item['amount'] / item['quantity']) if item['quantity'] > 0 and not item['missingAmounts'] and not item['missingQuantities'] else None
        item['amount'] = money(item['amount']) if not item['missingAmounts'] else None
        item['quantity'] = money(item['quantity'])
    return comparisons, issues, sorted(groups.values(), key=lambda x: number(x['amount']) or Decimal(0), reverse=True)
