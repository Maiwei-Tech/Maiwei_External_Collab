"""Header-only upload templates compatible with the existing importers."""
import io
import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill, Alignment
from fastapi import HTTPException
from procurement_clearance import service

NAMES = {'prices':'SKU均价表模板.xlsx','inventory':'库存总表模板.xlsx',
         'purchase-plans':'采购计划补充表模板.xlsx','supplier-return':'退供表参考模板.xlsx',
         'history-plans':'历史运营方案导入模板.xlsx'}


def generate(kind):
    if kind not in NAMES: raise HTTPException(404,'模板不存在')
    schemas = {
        'prices': {'SKU均价': ['SKU','单价']},
        'inventory': {'库存总表': service.REQUIRED},
        'purchase-plans': {'采购计划': ['SKU','品名','创建人','创建时间','仓库','计划编号','计划状态','商品备注','批次备注']},
        'supplier-return': {'退供表': ['SKU','品名','供应商','退供数量','退供原因','备注']},
        'history-plans': {name:['SKU','运营方案'] for name in ['亚马逊','演示业务组07','多多','希音','澳洲']},
    }
    wb=openpyxl.Workbook()
    wb.remove(wb.active)
    for name,headers in schemas[kind].items():
        sheet=wb.create_sheet(name)
        sheet.append(headers)
        sheet.freeze_panes='A2'
        sheet.auto_filter.ref=f'A1:{openpyxl.utils.get_column_letter(len(headers))}1'
        sheet.row_dimensions[1].height=32
        for cell in sheet[1]:
            cell.font=Font(name='微软雅黑',size=11,bold=True)
            cell.fill=PatternFill('solid',fgColor='E8EFF8')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            sheet.column_dimensions[cell.column_letter].width=24 if cell.value in {'SKU','品名','运营方案','备注','批次备注'} else 19
            note='从第2行填写真实数据；不改表头。模板不含示例数据。'
            if cell.value=='SKU': note+=' SKU按文本填写，保留前导零。'
            if cell.value=='仓库': note+=' 使用以下完整名称：'+ '、'.join(service.WAREHOUSES)
            if cell.value=='创建时间': note+=' 格式：2026-10-22 09:00:00。'
            if cell.value=='单价': note+=' 填写非负数字，单位元。'
            if cell.value=='运营方案': note+=' 非弃置方案请写明延长时间；空方案不导入。工作表名不可更改。'
            if kind=='supplier-return': note+=' 本表仅为参考格式，可使用原有退供表。'
            cell.comment=Comment(note,'迈为门户')
        for row in sheet.iter_rows(min_row=2,max_row=200,min_col=1,max_col=len(headers)):
            for cell in row:
                if headers[cell.column-1]=='SKU': cell.number_format='@'
    out=io.BytesIO()
    wb.save(out)
    wb.close()
    return out.getvalue()
