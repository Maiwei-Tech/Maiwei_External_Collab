"""迈为仓库模板：保留人工发货字段，右侧库存列和附表使用同一次查询结果。"""
from stock_check.timing import timed

import math
import re
import unicodedata
from copy import copy
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

MARKER = '迈为店铺库存快照'
QUERY_HEADERS = ['可用库存', '在途', '已签收未入库', '已发货未签收', '已下单未发货',
                 '已发货物流不明', '未找到采购单', '采购未下单', '签收时间', '说明', '查询时间', '可用＋已签收未入库']
DETAIL_FIELDS = ['signed', 'shipping', 'not_shipped', 'unknown', 'other', 'planned']
QUERY_SHEETS = ('组合品子件', '采购物流明细', '店铺商品对应')
SCOPE_SHEET = '_库存查询范围'


def text(cell, value):
    cell.value = str(value or '')
    cell.data_type = 's'


def copy_style(source, destination):
    for name in ('font', 'fill', 'border', 'alignment', 'protection'):
        setattr(destination, name, copy(getattr(source, name)))
    destination.number_format = source.number_format


def download_filename(store, queried_at):
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', store).strip(' .-')[:80] or '店铺'
    return '迈为发货计划-%s-%s.xlsx' % (safe, queried_at[:10])


def display_time(iso):
    return str(iso or '').replace('T', ' ')[:19]


def query_values(item, queried_at):
    detail = item.get('breakdown')
    values = [item['available'], item['transit']]
    supply = item.get('combo_supply')
    if supply and supply['status'] != 'ready':
        values[1] = '待核对'
    
    values += [detail.get(key, 0) if detail and not item.get('uneven') else None for key in DETAIL_FIELDS]
    values += [display_time(detail.get('signed_at')) if detail and not item.get('uneven') else '']
    notes = []
    if supply:
        notes.append(supply['note'])
        if supply['status'] == 'ready':
            notes.append('成品现货 %s 套；齐货待加工 %s 套；加工中 %s 套；未齐货 %s 套' % (
                supply['finished_quantity'], supply['ready_quantity'], supply['processing_quantity'],
                supply['incomplete_quantity']))
            notes.extend('%s / %s' % (plan['purchase_plan_sn'], plan['ptp_sn']) for plan in supply['plans'])
    if item.get('uneven'):
        notes.append('子件数量或物流状态不齐，明细见组合品子件')
    if item.get('mapping_ambiguous'):
        notes.append('多个 MSKU/FNSKU，见店铺商品对应后填写')
    elif not item.get('msku') or not item.get('fnsku'):
        notes.append('MSKU/FNSKU 不完整，请核对领星配对')
    if not item.get('name'):
        notes.append('产品名称未同步，请补填')
    values += ['；'.join(notes), display_time(queried_at)]
    fallback = None if item.get('combo') else item['available'] + (detail or {}).get('signed', 0)
    values.append(item.get('available_signed', fallback))
    return values


def _table(workbook, name, headers, rows, description):
    sheet = workbook.create_sheet(name)
    text(sheet['A1'], description)
    sheet.merge_cells(start_row=1, end_row=1, start_column=1, end_column=len(headers))
    sheet.append(headers)
    for values in rows:
        sheet.append(values)
    for cells in sheet:
        for cell in cells:
            if isinstance(cell.value, str):
                text(cell, cell.value)
            cell.alignment = Alignment(vertical='center', wrap_text=True)
    sheet.row_dimensions[1].height = 34
    sheet.row_dimensions[2].height = 32
    for cell in sheet[2]:
        cell.font = Font(bold=True, size=12)
        cell.fill = PatternFill('solid', fgColor='FFF2CC')
    for col in range(1, len(headers) + 1):
        sheet.column_dimensions[get_column_letter(col)].width = 26
    sheet.column_dimensions[get_column_letter(len(headers))].width = 58
    sheet.freeze_panes = 'A3'
    sheet.auto_filter.ref = 'A2:%s%d' % (get_column_letter(len(headers)), max(2, sheet.max_row))


def write_detail_sheets(workbook, items, mapping=None, stores=None):
    
    for name in QUERY_SHEETS:
        if name in workbook.sheetnames and (name != '店铺商品对应' or mapping is not None):
            del workbook[name]
    parts, shipments, links = [], [], []
    multiple = len(stores or ()) > 1
    for item in items:
        for child in item.get('parts') or []:
            detail = child.get('breakdown') or {}
            parts.append([item['sku'], child['sku'], child['per_set'], item['warehouse'],
                          child['available'], child['transit']] + [
                              detail.get(key) for key in DETAIL_FIELDS] + [detail.get('signed_at') or '', child.get('available_signed')])
        stocks = [item] + (item.get('parts') or [])
        for stock in stocks:
            for one in (stock.get('breakdown') or {}).get('shipments') or []:
                events = '\n'.join('%s %s' % (e.get('time', ''), e.get('desc', ''))
                                   for e in one.get('events') or [])
                shipments.append([item['sku'], stock['sku'], one['order_sn'], one['qty'], one.get('unit') or '件', one['parcels'],
                                  one['company'], one.get('carrier', ''), one['number'],
                                  {'signed': '已签收', 'shipping': '运输中'}.get(one['status'], '物流不明'),
                                  display_time(one.get('signed_at')), display_time(one.get('queried_at')),
                                  one.get('detail', ''), events])
        if mapping is not None:
            info = mapping[item['sku']]
            if multiple:
                for store, msku, fnsku in sorted(info['store_pairs']):
                    links.append([store, item['sku'], msku, fnsku, info['name']])
            elif len(info['pairs']) > 1:
                for msku, fnsku in sorted(info['pairs']):
                    links.append([item['sku'], msku, fnsku, info['name']])
    _table(workbook, '组合品子件', ['主SKU', '子件SKU', '每套件数', '仓库', '可用件数', '待到货件数',
           *QUERY_HEADERS[2:9], '可用＋已签收未入库件数'], parts, '组合品按套独立估算；本表子件库存按件，共用子件未预留。')
    _table(workbook, '采购物流明细', ['主SKU', '查询SKU', '采购单号', '采购单待到货量', '数量单位', '同单包裹数',
           '采购物流商', '实际物流代码', '快递单号', '物流状态', '签收时间', '物流查询时间', '查询说明', '轨迹原文'],
           shipments, '同一采购单的待到货量会随各包裹重复展示，不能逐包裹相加。')
    if mapping is not None:
        _table(workbook, '店铺商品对应', (['店铺'] if multiple else []) + ['SKU', 'MSKU', 'FNSKU', '产品名称'], links,
               '主表编码空白时请在此选择实际发货商品；本表不替代领星配对。')


def is_generated(workbook):
    return str(workbook.ws['A1'].value or '').startswith(MARKER)


def store_scope(workbook):
    """保留多店查询范围；运营把 A3 改成单店后，后续库存就按该单店刷新。"""
    current = str(workbook.ws['A3'].value or '').strip()
    if SCOPE_SHEET in workbook.wb.sheetnames:
        sheet = workbook.wb[SCOPE_SHEET]
        names = [str(sheet.cell(row, 1).value or '').strip() for row in range(2, sheet.max_row + 1)]
        names = [name for name in names if name]
        if sheet['A1'].value == MARKER and current == '、'.join(names):
            return names
    return [current]


def refresh_query_columns(workbook, layout, items, queried_at):
    """上传生成表后刷新自己的列与物流附表，不重写发货数量、箱数或编码。"""
    workbook.ws.freeze_panes = None
    columns = {str(workbook.ws.cell(layout.header_row, col).value or ''): col
               for col in range(1, workbook.ws.max_column + 1)}
    
    header = QUERY_HEADERS[-1]
    if header not in columns:
        col = workbook.ws.max_column + 1
        cell = workbook.ws.cell(layout.header_row, col)
        copy_style(workbook.ws.cell(layout.header_row, columns.get(QUERY_HEADERS[0], 19)), cell)
        text(cell, header)
        workbook.ws.column_dimensions[get_column_letter(col)].width = 26
        columns[header] = col
        for row, _ in layout.sku_rows:
            copy_style(workbook.ws.cell(row, columns.get(QUERY_HEADERS[0], 19)), workbook.ws.cell(row, col))
    for row, sku in layout.sku_rows:
        values = query_values(items[sku], queried_at)
        workbook.ws.row_dimensions[row].height = max(workbook.ws.row_dimensions[row].height or 38,
            min(120, math.ceil(len(values[QUERY_HEADERS.index('说明')]) / 14) * 24 + 12))
        for header, value in zip(QUERY_HEADERS, values):
            if header in columns:
                cell = workbook.ws.cell(row, columns[header])
                text(cell, value) if isinstance(value, str) else setattr(cell, 'value', value)
    for row in range(layout.header_row + 1, workbook.ws.max_row + 1):
        cell = workbook.ws.cell(row, 1)
        if isinstance(cell.value, str) and cell.value.startswith('备注：') and '查询时间：' in cell.value:
            text(cell, cell.value.rsplit('查询时间：', 1)[0] + '查询时间：' + display_time(queried_at))
            break
    
    write_detail_sheets(workbook.wb, list(items.values()))


def clean_row_height(sheet, row):
    """按模板列宽和字号估计文本换行；极长编码仅缩小自己的字体，守住 Excel 行高上限。"""
    heights = [38]
    maximum = 409.5
    for start, end in ((1, 1), (2, 4), (6, 6), (7, 7)):
        cell = sheet.cell(row, start)
        value = str(cell.value or '')
        if not value:
            continue
        
        width = sum((sheet.column_dimensions[get_column_letter(col)].width or 13) * 5.25 + 3.75
                    for col in range(start, end + 1))
        width = max(1, (width - 8) * .9)
        size = float(cell.font.sz or 11)
        bold = 1.05 if cell.font.bold else 1

        def height(font_size):
            lines = 0
            for line in value.split('\n'):
                units = sum(1 if unicodedata.east_asian_width(char) in ('W', 'F')
                            else .95 if char in 'MW@'
                            else .3 if char in "ilI.,:;!|'"
                            else .65 for char in line)
                lines += max(1, math.ceil(units * font_size * bold / width))
            return lines * font_size * 1.35 + 8

        required = height(size)
        while required > maximum and size > 8:
            size = max(8, math.floor(size * math.sqrt((maximum - 8) / (required - 8)) * .95 * 2) / 2)
            font = copy(cell.font)
            font.sz = size
            cell.font = font
            required = height(size)
        heights.append(min(maximum, required))
    return max(heights)


@timed('workbook')
def build_workbook(store, shipper, items, mapping, queried_at, template=None, stores=None, *, _clean=False):
    template = load_workbook(BytesIO(template) if template else Path(__file__).with_name('stock_template.xlsx')).active
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '迈为发货计划'
    count = len(items) if _clean else max(16, len(items))
    shift = count - 16
    
    for col in range(1, 19):
        letter = get_column_letter(col)
        sheet.column_dimensions[letter] = copy(template.column_dimensions[letter])
    for row in range(1, 35):
        if 6 <= row <= 21:
            continue
        target = row + shift if row >= 22 else row
        sheet.row_dimensions[target] = copy(template.row_dimensions[row])
        for col in range(1, 19):
            src, dest = template.cell(row, col), sheet.cell(target, col)
            copy_style(src, dest)
            if src.data_type == 'f':
                dest.value = Translator(src.value, origin=src.coordinate).translate_formula(dest.coordinate)
            elif isinstance(src.value, str):
                text(dest, src.value)
            else:
                dest.value = src.value
    for merge in template.merged_cells.ranges:
        if merge.max_col > 18 or 6 <= merge.min_row <= 21:
            continue
        offset = shift if merge.min_row >= 22 else 0
        sheet.merge_cells(start_row=merge.min_row + offset, end_row=merge.max_row + offset,
                          start_column=merge.min_col, end_column=merge.max_col)
    for index in range(count):
        row = index + 6
        for col in range(1, 19 if _clean else 19 + len(QUERY_HEADERS)):
            copy_style(template.cell(6, min(col, 18)), sheet.cell(row, col))
        sheet.merge_cells(start_row=row, end_row=row, start_column=2, end_column=4)
        sheet.row_dimensions[row].height = 38
        sheet.cell(row, 18, '=SUM(J%d:Q%d)' % (row, row))
        if index >= len(items):
            continue
        item = items[index]
        for col, key in ((1, 'sku'), (2, 'name'), (6, 'msku'), (7, 'fnsku')):
            text(sheet.cell(row, col), '' if _clean and col in (6, 7) and item.get('mapping_ambiguous')
                 else item.get(key))
        if not _clean:
            text(sheet.cell(row, 8), '组合' if item.get('combo') or item.get('product_type') == '组合' else '普通')
        if _clean:
            sheet.cell(row, 5, item['planned'])
            reservation_note = item.get('processing_reservation_note') or ''
            if reservation_note:
                sheet.cell(row, 1).comment = Comment(reservation_note, '库存查询')
        sheet.cell(row, 2).alignment = Alignment(vertical='center', wrap_text=True)
        sheet.row_dimensions[row].height = (clean_row_height(sheet, row) if _clean else
            max(38, min(120, math.ceil(len(item.get('name') or '') / 32) * 18 + 6)))
        if _clean:
            continue
        values = query_values(item, queried_at)
        sheet.row_dimensions[row].height = max(sheet.row_dimensions[row].height,
                                              min(120, math.ceil(len(values[QUERY_HEADERS.index('说明')]) / 14) * 24 + 12))
        for col, value in enumerate(values, 19):
            cell = sheet.cell(row, col)
            text(cell, value) if isinstance(value, str) else setattr(cell, 'value', value)
            cell.alignment = Alignment(vertical='center', wrap_text=True)
    for col, header in enumerate(() if _clean else QUERY_HEADERS, 19):
        cell = sheet.cell(5, col)
        copy_style(template.cell(5, 18), cell)
        text(cell, header)
        cell.alignment = Alignment(vertical='center', wrap_text=True)
        sheet.column_dimensions[get_column_letter(col)].width = 18 if col < 27 else 34
    remark = ('备注：' if _clean else '备注：计划发货数量请填写；右侧库存列和附表供参考，正式提交前可删除。'
              ' 库存按本店＋公共，组合品独立估算，共用子件未预留。查询时间：' + display_time(queried_at))
    if _clean:
        affected = list(dict.fromkeys(str(item['sku']) for item in items
                                     if item.get('processing_reservation_note')))
        if affected:
            listed = '、'.join(affected[:20])
            more = '等 %d 个 SKU' % len(affected) if len(affected) > 20 else ''
            remark += '加工预留需核对：%s%s。各行说明见商品 SKU 单元格批注。' % (listed, more)
    for address, value in {'A1': '迈为发货计划表' if _clean else MARKER + ' · 迈为发货计划表', 'A3': store, 'B3': shipper,
            'E3': '', 'G3': '', 'I3': '', 'K3': '', 'N3': '',
            'A%d' % (22 + shift): remark}.items():
        text(sheet[address], value)
    sheet.row_dimensions[22 + shift].height = (max(44, min(409, math.ceil(len(remark) / 65) * 22 + 12))
                                              if _clean else 44)
    sheet.cell(22 + shift, 1).alignment = Alignment(vertical='center', wrap_text=True)
    sheet.freeze_panes = None
    if not _clean and len(stores or ()) > 1:
        sheet['A3'].alignment = Alignment(vertical='center', wrap_text=True)
        sheet.row_dimensions[3].height = min(96, max(38, math.ceil(len(store) / 14) * 20))
        scope = workbook.create_sheet(SCOPE_SHEET)
        text(scope['A1'], MARKER)
        for row, name in enumerate(stores, 2):
            text(scope.cell(row, 1), name)
        scope.sheet_state = 'hidden'
    sheet.print_area = 'A1:R%d' % (34 + shift)
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    if not _clean:
        write_detail_sheets(workbook, items, mapping, stores=stores)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_clean_workbook(store, shipper, items, template=None):
    """只导出当前筛选/排序后的正数计划行；不补库存列、物流附表或隐藏范围。"""
    from stock_check.core.runtime import StockProblem

    if not isinstance(items, list) or len(items) > 10_000:
        raise StockProblem("发货计划最多 10,000 个 SKU。")
    selected = []
    for item in items:
        if not isinstance(item, dict):
            raise StockProblem("发货计划行格式不对。")
        quantity = item.get("planned")
        if quantity is None:
            continue
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
            raise StockProblem("计划发货数量要是不小于 0 的整数。")
        if quantity > 0:
            selected.append(item)
    if not selected:
        raise StockProblem("请先填写至少一个 SKU 的计划发货数量。")
    return build_workbook(store, shipper, selected, None, "", template=template, _clean=True)
