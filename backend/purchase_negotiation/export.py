"""Small native XLSX writer; text is always an inline string, never a formula."""
from io import BytesIO
from datetime import datetime
from decimal import Decimal
import math
import unicodedata
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile
import re


def column(index):
    value = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        value = chr(65 + remainder) + value
    return value


def xml_text(value):
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value))[:32767])


def workbook(sheets):
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as z:
        overrides = ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets)+1))
        z.writestr('[Content_Types].xml', f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>{overrides}</Types>')
        z.writestr('_rels/.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        titles = ''.join(f'<sheet name="{xml_text(name)}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _) in enumerate(sheets, 1))
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>{titles}</sheets></workbook>')
        relationships = ''.join(f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets)+1))
        z.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{relationships}<Relationship Id="styles" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
        z.writestr('xl/styles.xml', f'<styleSheet xmlns="{ns}"><numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0.00"/><numFmt numFmtId="165" formatCode="yyyy-mm-dd hh:mm:ss"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/></font><font><b/><sz val="11"/><name val="Microsoft YaHei"/><color rgb="FFFFFFFF"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF334155"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="5"><xf fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" vertical="center"/></xf><xf fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" horizontal="center" vertical="center"/></xf><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for sheet_index, (_, rows) in enumerate(sheets, 1):
            data = []
            widths_by_col = []
            for header in rows[0]:
                width = 23
                if header == '品名': width = 45
                elif '供应商' in header: width = 38
                elif header in ('议价依据', '待核对事项'): width = 52
                elif header == '内容': width = 90
                elif '数' in header or '价' in header or '金额' in header: width = 18
                widths_by_col.append(width)
            for rn, row in enumerate(rows, 1):
                cells = []
                height = 34 if rn == 1 else 23
                for cn, value in enumerate(row, 1):
                    ref = f'{column(cn)}{rn}'
                    if value is None:
                        continue
                    if isinstance(value, datetime):
                        serial = (value - datetime(1899, 12, 30)).total_seconds() / 86400
                        cells.append(f'<c r="{ref}" s="3"><v>{serial}</v></c>')
                    elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) and math.isfinite(value):
                        cells.append(f'<c r="{ref}" s="{1 if rn == 1 else 4 if value == int(value) else 2}"><v>{value}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}" s="{1 if rn == 1 else 0}" t="inlineStr"><is><t xml:space="preserve">{xml_text(value)}</t></is></c>')
                        units = sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in str(value))
                        height = max(height, min(220, 18 * math.ceil(units / max(1, widths_by_col[cn-1]-2)) + 8))
                data.append(f'<row r="{rn}" ht="{height}" customHeight="1">{"".join(cells)}</row>')
            cols = len(rows[0]) if rows else 1
            widths = ''.join(f'<col min="{i}" max="{i}" width="{widths_by_col[i-1]}" customWidth="1"/>' for i in range(1, cols+1))
            sheet = f'<worksheet xmlns="{ns}"><sheetViews><sheetView workbookViewId="0" showGridLines="0"><pane xSplit="2" ySplit="1" topLeftCell="C2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><cols>{widths}</cols><sheetData>{"".join(data)}</sheetData><autoFilter ref="A1:{column(cols)}{max(1,len(rows))}"/></worksheet>'
            z.writestr(f'xl/worksheets/sheet{sheet_index}.xml', sheet)
    return output.getvalue()


def export_report(report):
    sheets = []
    monthly = [['仓库分区','SKU','品名','币种','月份','是否完整月','实际下单采购量','商品金额','采购单数','最近完整月增量','最近完整月增幅(%)','单价超过15元(CNY)','口径']]
    evidence = [["仓库分区", "SKU", "采购单号", "采购明细ID", "下单时间", "创建时间", "供应商", "采购数量", "采购单价", "采购金额", "币种", "采购状态", "含税标识", "税率", "品名"]]
    suppliers = [["仓库分区", "供应商", "币种", "SKU数", "采购数量", "采购金额", "采购单数", "采购行数"]]
    for group in report['groups']:
        
        
        wide = report.get('scope') == 'top'
        count = min(100, max((len(r['batches']) for r in group['items']), default=0)) if wide else 0
        headers = ["SKU", "品名", "求和项:采购量", "最新采购单价", "最新下单供应商", "总采购数量", "总采购金额", "币种", "采购单数", "议价依据", "待核对事项"]
        if not wide: headers.append('最近下单时间')
        for i in range(1, count+1): headers.extend([f'下单时间{i}', f'采购数{i}'])
        rows = [headers]
        for item in group['items']:
            trend=item.get('monthly_trend',{}); comparison=trend.get('comparison') or {}
            for month in trend.get('months',[]):
                monthly.append([group['label'],item['sku'],item['product_name'],item['currency'],month['month'],'是' if month['complete'] else '否',month['quantity'],month['amount'],month['order_count'],comparison.get('delta') if month['month']==comparison.get('latest_month') else None,comparison.get('growth_percent') if month['month']==comparison.get('latest_month') else None,'是' if item.get('high_price') else '否',trend['basis']])
            warnings = list(item['warnings'])
            if wide and len(item['batches']) > count: warnings.append('更多批次请查看采购单据依据表，汇总包含全部批次')
            row = [item['sku'], item['product_name'], item['quantity'], item['latest_price'], item['latest_supplier'], item['quantity'], item['amount'], item['currency'], item['order_count'], '；'.join(item['reasons']), '；'.join(warnings)]
            if not wide: row.append(datetime.fromisoformat(item['latest_order_time']) if item['latest_order_time'] else None)
            for batch in item['batches'][:count]:
                row.extend([datetime.fromisoformat(batch['order_time']) if batch['order_time'] else '未下单', batch['quantity']])
            rows.append(row)
        sheets.append((group['label'], rows))
        for b in group['records']:
            evidence.append([group['label'], b['sku'], b['order_sn'], str(b['item_id']),
                datetime.fromisoformat(b['order_time']) if b['order_time'] else None,
                datetime.fromisoformat(b['create_time']) if b['create_time'] else None,
                b['supplier'], b['quantity'], b['price'], b['amount'], b['currency'], b['status'], str(b['is_tax']), b['tax_rate'], b['product_name']])
        for value in group['suppliers']:
            suppliers.append([group['label'], value['name'], value['currency'], value['sku_count'], value['quantity'], value['amount'], value['order_count'], value['records']])
    metadata = [["项目", "内容"], ["统计区间", report['start']+' 至 '+report['end']], ["筛选口径", report['date_basis']], ["数据同步水位", report['source_watermark']], ["生成时间", report['generated_at']], ["关键词", report['keyword']], ["数据范围", '全部数据' if report.get('scope') == 'all' else 'Top辅助清单'], ['采购批次', '完整批次在采购单据依据表；Top宽表至多展示100组时间/数量，不限制单据依据表']]
    metadata.extend(["统计说明", note] for note in report['notes'])
    return workbook(sheets + [("供应商汇总", suppliers), ("采购单据依据", evidence), ('月度采购趋势',monthly), ("统计口径", metadata)])
