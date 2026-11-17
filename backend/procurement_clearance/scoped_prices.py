"""Two purchaser workbooks: exact SKU and product/child sheet, never cross scope."""
import io
import zipfile

import openpyxl

from procurement_clearance import service

SCOPES = {'multi': ('multi',), 'amazon': ('amazon', 'distribution', 'australia')}
SHEETS = {'产品均价': False, '子体均价': True}


def read(content, scope):
    if scope not in SCOPES:
        raise service.ConversionError('请选择多平台或亚马逊均价文件')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 1024 * 1024 * 1024:
                raise service.ConversionError('均价文件解压后超过1GB')
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        if isinstance(exc, service.ConversionError): raise
        raise service.ConversionError('无法读取均价文件，请上传有效的.xlsx文件') from None
    result, stats = {}, {}
    try:
        for title, child in SHEETS.items():
            if title not in book.sheetnames:
                raise service.ConversionError(f'均价文件缺少“{title}”工作表')
            sheet = book[title]
            rows = sheet.iter_rows()
            header = [service.normalized(c.value) for c in next(rows, ())]
            if header.count('sku') != 1 or header.count('均价') != 1:
                raise service.ConversionError(f'{title}必须包含唯一的SKU和均价列')
            si, pi = header.index('sku'), header.index('均价')
            values = {}
            for line, cells in enumerate(rows, 2):
                if line > service.MAX_ROWS + 1:
                    raise service.ConversionError(f'{title}超过15万行')
                if not any(c.value is not None for c in cells): continue
                sku = service.sku_value(cells[si].value, cells[si].number_format)
                if sku in {'总计', '合计', '总和'}: continue
                if not sku: raise service.ConversionError(f'{title}第{line}行SKU为空')
                value = cells[pi].value
                if value is None or cells[pi].data_type == 'e':
                    raise service.ConversionError(f'{title}第{line}行 {sku} 均价缺失或公式错误，请在Excel中重新计算并保存')
                price = service.number(value, f'{title}第{line}行均价')
                key = sku.casefold()
                if key in values and values[key] != price:
                    raise service.ConversionError(f'{title}的SKU {sku}存在不同均价')
                values[key] = price
            if not values: raise service.ConversionError(f'{title}没有可用SKU')
            stats[title] = {'rows': len(values), 'zeroPrices': sum(p == 0 for p in values.values())}
            for group in SCOPES[scope]:
                result[group + ('_child' if child else '')] = values
    finally:
        book.close()
    return result, stats


def export(prices):
    """Small internal price index; original uploaded workbooks are kept separately."""
    book = openpyxl.Workbook(write_only=True)
    for key, values in prices.items():
        sheet = book.create_sheet(key)
        sheet.append(['SKU', '均价'])
        for sku, price in values.items():
            cell = openpyxl.cell.WriteOnlyCell(sheet, sku)
            cell.data_type = 's'
            sheet.append([cell, price])
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()
