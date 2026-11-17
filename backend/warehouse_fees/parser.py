"""Read cached values, never execute uploaded formulas. Keep each reporting grain separate."""
import io
import re
import zipfile
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import openpyxl

TYPES = {'qc': '质检入库', 'unpack': '拆货', 'borrow': '借货', 'storage': '延长在仓',
         'abnormal': '来货异常', 'shipping': '发货出库', 'sample': '寄样出库', 'disposal': '弃置出库'}
SKU_COLUMNS = {'qc': (2, 3), 'unpack': (5, 6), 'borrow': (8, 9), 'storage': (11, 12),
               'abnormal': (14, 15), 'shipping': (18, 19), 'sample': (21, 22), 'disposal': (24, 25)}
PARSER_VERSION = 2


def split_owner(value):
    """Only split explicitly supplied group-owner labels; never infer missing people."""
    parts = re.split(r'[-－—]', text(value), maxsplit=1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ''


def decimal(value):
    if value is None or str(value).strip() == '': return None
    try:
        result = Decimal(str(value).replace(',', '').strip())
        if not result.is_finite() or abs(result) >= Decimal('1e18'): raise ValueError()
        return result.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    except (ValueError, InvalidOperation):
        raise ValueError('不是有效金额或数量') from None


def text(value):
    if value is None: return ''
    if isinstance(value, (datetime, date)): return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    return str(value).strip()


def parse(content):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(x.file_size for x in archive.infolist()) > 150 * 1024 * 1024: raise ValueError('文件解压后超过150MB')
        values = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        formulas = openpyxl.load_workbook(io.BytesIO(content), data_only=False, read_only=True)
    except (OSError, zipfile.BadZipFile, KeyError):
        raise ValueError('无法读取xlsx文件') from None
    lines, issues = [], []
    issue_counts = Counter()

    def issue(sheet, row, message, severity='warning'):
        issue_counts[severity] += 1
        if len(issues) < 1500: issues.append({'sheet': sheet, 'row': row, 'message': message, 'severity': severity})

    def number(value, sheet, row, label):
        try: return decimal(value)
        except ValueError:
            issue(sheet, row, label + '无效：' + text(value), 'error')
            return None

    def line(grain, typ, sheet, row, **fields):
        result = {'grain': grain, 'fee_type': typ, 'sheet': sheet, 'source_row': row, 'payload': {},
                  'sku': '', 'group_name': '', 'owner_name': '', 'warehouse': '', 'document_no': '', 'business_date': '',
                  'quantity': None, 'amount': None, **fields}
        lines.append(result)

    try:
        data = {}
        source_formulas = {}
        sku_formats = {}
        cells_read = 0
        for sheet in values:
            if sheet.title not in {'汇总', '按sku打包费', 'SKU费用', '组别费用'}: continue
            sheet.reset_dimensions()
            rows = []
            for row in sheet.iter_rows(values_only=True):
                cells_read += len(row)
                if len(rows) >= 150000 or cells_read > 3000000: raise ValueError('工作簿数据过大，请拆分')
                rows.append(list(row))
            data[sheet.title] = rows
            f = formulas[sheet.title]
            f.reset_dimensions()
            source_formulas[sheet.title] = {}
            for row_no, row in enumerate(f.iter_rows(), 1):
                for col_no, cell in enumerate(row, 1):
                    if sheet.title == '按sku打包费' and col_no == 1: sku_formats[row_no] = cell.number_format
                    if cell.data_type == 'f': source_formulas[sheet.title].setdefault(row_no, {})[col_no] = cell.value
            for row_no, row in enumerate(rows, 1):
                for col, value in enumerate(row, 1):
                    if isinstance(value, str) and value.startswith(('#N/A', '#REF!', '#VALUE!', '#DIV/0!', '#NUM!', '#NAME?')):
                        issue(sheet.title, row_no, f'第{col}列含Excel错误：{value}')

        def payload(sheet, row_no, row):
            return {'values': [text(v) if not isinstance(v, (int, float, bool, type(None))) else v for v in row],
                    'formulas': source_formulas[sheet].get(row_no, {})}

        standard = 'SKU费用' in data
        if standard:
            for sheet, grain, key in [('SKU费用', 'sku', 'sku'), ('组别费用', 'group', 'group_name')]:
                if sheet not in data: continue
                rows = data[sheet]
                expected = ['SKU' if grain == 'sku' else '组别', '费用类型', '数量', '金额']
                if [text(v) for v in rows[0][:4]] != expected: raise ValueError(sheet + '表头应为：' + '、'.join(expected))
                for row_no, row in enumerate(rows[1:], 2):
                    if not any(v is not None for v in row): continue
                    if len(row) < 4: raise ValueError(sheet + '数据列不完整')
                    typ = next((k for k, v in TYPES.items() if text(row[1]) in {k, v}), None)
                    if not typ or not text(row[0]):
                        issue(sheet, row_no, '缺少标识或未知费用类型', 'error'); continue
                    line(grain, typ, sheet, row_no, **{key: text(row[0])},
                         quantity=number(row[2], sheet, row_no, '数量'), amount=number(row[3], sheet, row_no, '金额'),
                         payload=payload(sheet, row_no, row))
                    if grain == 'group':
                        lines[-1]['group_name'], lines[-1]['owner_name'] = split_owner(row[0])
            declared = number(data.get('汇总', [[None], [None, None]])[1][1], '汇总', 2, '总金额') if '汇总' in data else None
        else:
            if not {'按sku打包费', '汇总'}.issubset(data): raise ValueError('请选择原始月度打包费工作簿，或下载标准导入模板')
            sku_rows, summary_rows = data['按sku打包费'], data['汇总']
            if len(sku_rows) < 4 or len(summary_rows) < 5: raise ValueError('工作簿缺少费用明细')
            expected_headers = {0: 'SKU', 1: '入库量', 2: '费用', 4: '入库量', 5: '费用', 7: '入库量', 8: '费用',
                                10: '延长在仓数量', 11: '费用', 13: '不良数量', 14: '费用', 17: '出库量', 18: '出货费用（元）',
                                20: '寄样数量', 21: '费用（元）', 23: '弃置数量', 24: '费用（元）'}
            for col, label in expected_headers.items():
                actual = sku_rows[0][col] if col == 0 else sku_rows[2][col]
                if text(actual) != label: raise ValueError(f'按sku打包费第{col+1}列表头不符，请核对模板')
            if text(summary_rows[1][0]) != '组别' or text(summary_rows[2][9]) != '入库打包费总计' or text(summary_rows[2][14]) != '出库打包费总计':
                raise ValueError('汇总工作表的组别或费用汇总列不符合模板')
            for row_no, row in enumerate(sku_rows[3:], 4):
                if not row or not text(row[0]): continue
                sku = text(row[0])
                
                if isinstance(row[0], (int, float)):
                    sku = str(int(row[0])) if row[0] == int(row[0]) else text(row[0])
                    if re.fullmatch('0+', sku_formats.get(row_no, '')): sku = sku.zfill(len(sku_formats[row_no]))
                for typ, (qty, amt) in SKU_COLUMNS.items():
                    q, a = row[qty-1], row[amt-1]
                    if q is None and a is None: continue
                    line('sku', typ, '按sku打包费', row_no, sku=sku,
                         quantity=number(q, '按sku打包费', row_no, '数量'), amount=number(a, '按sku打包费', row_no, '金额'),
                         payload=payload('按sku打包费', row_no, row))
            for row_no, row in enumerate(summary_rows[4:], 5):
                if not text(row[0]): continue
                qty = {'qc': (number(row[1], '汇总', row_no, '单品数量') or Decimal(0)) + (number(row[3], '汇总', row_no, '组合数量') or Decimal(0)), 'shipping': row[10]}
                amounts = {'qc': [row[2], row[4]], 'unpack': [row[5]], 'borrow': [row[6]], 'storage': [row[7]],
                           'abnormal': [row[8]], 'shipping': [row[11]], 'sample': [row[12]], 'disposal': [row[13]]}
                for typ, entries in amounts.items():
                    parsed = [number(v, '汇总', row_no, TYPES[typ]) for v in entries]
                    amount = sum((v for v in parsed if v is not None), Decimal(0)) if any(v is not None for v in parsed) else None
                    group_name, owner_name = split_owner(row[0])
                    line('group', typ, '汇总', row_no, group_name=group_name, owner_name=owner_name,
                         quantity=number(qty.get(typ), '汇总', row_no, '数量'), amount=amount,
                         payload=payload('汇总', row_no, row))
            declared = number(summary_rows[4][16], '汇总', 5, '项目总计')
            
            for sheet, rows, start in [('汇总', summary_rows, 1), ('按sku打包费', sku_rows, 4)]:
                for row_no, row in enumerate(rows[start-1:], start):
                    if not any(v is not None for v in row): continue
                    group_name, owner_name = split_owner(row[0]) if sheet == '汇总' else ('', '')
                    source_sku = text(row[0]) if sheet == '按sku打包费' else ''
                    if sheet == '按sku打包费' and isinstance(row[0], (int, float)):
                        source_sku = str(int(row[0])) if row[0] == int(row[0]) else text(row[0])
                        if re.fullmatch('0+', sku_formats.get(row_no, '')): source_sku = source_sku.zfill(len(sku_formats[row_no]))
                    line('source', '', sheet, row_no, sku=source_sku,
                         group_name=group_name, owner_name=owner_name, payload=payload(sheet, row_no, row))
        if declared is None: issue('汇总', 1, '缺少项目总金额，无法核对', 'error')
        if not any(r['grain'] == 'sku' for r in lines): issue('SKU费用', 1, '没有SKU费用明细', 'error')
        for row in lines:
            if row['grain'] in {'sku', 'group'} and row['amount'] is None and row['quantity'] not in {None, Decimal(0)}:
                issue(row['sheet'], row['source_row'], '有数量但缺少费用，需核对', 'error')
        summary = reconcile(lines, declared)
        summary.update({'blockingErrors': issue_counts['error'], 'warningCount': issue_counts['warning'],
                        'parserVersion': PARSER_VERSION, 'sheetCount': len(data),
                        'sourceHeaders': {k: v[:4 if k == '汇总' else 3] for k, v in data.items() if k in {'汇总', '按sku打包费'}}, 'skuCount': len({r['sku'] for r in lines if r['grain'] == 'sku'}),
                        'lineCount': len(lines), 'issueDetailsTruncated': sum(issue_counts.values()) > len(issues)})
        return lines, summary, issues
    finally:
        values.close(); formulas.close()


def reconcile(lines, declared):
    result = {'declaredTotal': str(declared) if declared is not None else None, 'byType': []}
    totals = {}
    for grain in ('sku', 'group'):
        totals[grain] = sum((r['amount'] for r in lines if r['grain'] == grain and r['amount'] is not None), Decimal(0))
        result[grain + 'Total'] = str(totals[grain])
    has_groups = any(r['grain'] == 'group' for r in lines)
    if not has_groups: result['groupTotal'] = None
    balanced = declared is not None and totals['sku'] == declared and (not has_groups or totals['group'] == declared)
    for typ, name in TYPES.items():
        amounts = {g: sum((r['amount'] for r in lines if r['grain'] == g and r['fee_type'] == typ and r['amount'] is not None), Decimal(0)) for g in ('sku', 'group')}
        result['byType'].append({'type': typ, 'name': name, 'skuAmount': str(amounts['sku']), 'groupAmount': str(amounts['group']),
                                 'difference': str(amounts['sku']-amounts['group']) if has_groups else None})
        if has_groups and amounts['sku'] != amounts['group']: balanced = False
    result['balanced'] = balanced
    return result
