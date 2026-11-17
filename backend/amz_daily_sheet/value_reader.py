"""每日单量的只读数据视图；不用于保存或改写工作簿。"""
from __future__ import annotations

import re
from io import BytesIO
from xml.parsers import expat

from openpyxl import load_workbook
from openpyxl.worksheet._reader import WorkSheetParser


_CONDITIONAL_FORMATTING = re.compile(
    rb"<conditionalFormatting\b[^>]*?(?:/>|>.*?</conditionalFormatting>)",
    re.DOTALL,
)


def _value_xml(xml: bytes) -> bytes:
    
    
    boundary = xml.rfind(b"</sheetData>")
    if boundary < 0:
        return xml
    boundary += len(b"</sheetData>")
    if b"<conditionalFormatting" not in xml[boundary:]:
        return xml
    
    
    expat.ParserCreate().Parse(xml, True)
    values = xml[:boundary] + _CONDITIONAL_FORMATTING.sub(b"", xml[boundary:])
    try:
        expat.ParserCreate().Parse(values, True)
    except expat.ExpatError:
        
        return xml
    return values


def load_value_workbook(path, sheet_name: str):
    """保留 openpyxl 的单元格解码，只省去目标表条件格式的对象解析。

    _get_source 是锁定版本 openpyxl 3.1.5 的只读 worksheet 接口。
    仅替换这个工作簿内一个 worksheet 实例的读取源，不全局 patch，
    不改 ZIP 或落盘文件；改写器始终读取原始文件，最终格式不受影响。
    """
    workbook = load_workbook(path, read_only=True, data_only=False)
    if sheet_name in workbook.sheetnames:
        worksheet = workbook[sheet_name]
        original_source = worksheet._get_source

        def value_source():
            with original_source() as source:
                return BytesIO(_value_xml(source.read()))

        worksheet._get_source = value_source
    return workbook


def iter_value_rows(worksheet):
    """只遍历 XML 中实际存在的行；不把尾部格式撑大的已用区域补成百万空行。

    继续使用锁定版本 openpyxl 3.1.5 的解码器，保留共享/数组公式、日期等语义。
    不按 dimension 截断：边界之外的真实单元格也要参与校验。
    """
    workbook = worksheet.parent
    previous = 0
    with worksheet._get_source() as source:
        parser = WorkSheetParser(
            source, worksheet._shared_strings, data_only=workbook.data_only,
            epoch=workbook.epoch, date_formats=workbook._date_formats,
            timedelta_formats=workbook._timedelta_formats,
        )
        for number, cells in parser.parse():
            if number <= previous:
                raise ValueError(f"工作表行号未按顺序排列: {number}")
            previous = number
            values = {}
            seen = set()
            for cell in cells:
                column = cell["column"]
                if cell["row"] != number or column in seen:
                    raise ValueError(f"工作表单元格坐标异常: 行 {number} 列 {column}")
                seen.add(column)
                value = cell["value"]
                if value is not None and value != "":
                    values[column] = value
            if values:
                yield number, values
