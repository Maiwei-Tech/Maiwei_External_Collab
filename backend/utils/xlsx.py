"""
Excel xlsx 模板生成 / 解析共享工具。

被 backend/employee_accounts/router.py 和 backend/todo/router.py 用于批量导入。

共享开发依据见仓库 PROJECT_DOCUMENTATION.md 及 docs/modules/ 对应模块文档；个人计划文件不作为团队依赖。
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation



_HEADER_FONT = Font(bold=True, size=11)
_HEADER_FONT_REQUIRED = Font(bold=True, size=11, color="E0433C")  
_HEADER_FILL = PatternFill(start_color="F1F3F5", end_color="F1F3F5", fill_type="solid")
_HEADER_ALIGN = Alignment(horizontal="left", vertical="center")


_SAMPLE_FONT = Font(italic=True, size=10, color="999999")


_INSTRUCTION_FONT = Font(italic=True, size=10, color="6B7280")
_INSTRUCTION_FILL = PatternFill(start_color="F1F3F5", end_color="F1F3F5", fill_type="solid")
_INSTRUCTION_ALIGN = Alignment(horizontal="left", vertical="center", wrap_text=True)


_DATA_RANGE_END = 1000


def make_template_xlsx(
    headers: list[str],
    sample_rows: list[list[Any]],
    *,
    sheet_name: str = "Sheet1",
    dropdowns: dict[str, list[str]] | None = None,
    date_columns: list[str] | None = None,
    instruction: str | None = None,
    required_headers: list[str] | None = None,
) -> bytes:
    """
    生成 .xlsx 模板字节流。

    Args:
        headers: 表头列名
        sample_rows: 示例行数据(可空,斜体灰字)
        sheet_name: 主 sheet 名
        dropdowns: {header_name: [option, ...]} 给指定列加 Data Validation(下拉)
            * errorStyle='warning' → 允许自定义值
            * 选项拼接 > 250 字符自动用隐藏 sheet 引用规避 255 字符限制
        date_columns: 这些列单元格 NumberFormat='yyyy-mm-dd hh:mm'(Excel 识别为日期)
        instruction: 顶部说明文本(可多行,跨列 merge,中灰斜体浅灰底)
            * 传了 instruction → 第 1 行是说明,第 2 行是 header,数据从第 3 行起
            * 不传 → 第 1 行是 header,数据从第 2 行起(向后兼容)
        required_headers: 必填列名集合 — 这些列的表头用红色字(`var(--danger)`),
            其他列保持黑色

    Returns:
        xlsx 文件字节流
    """
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    n_cols = len(headers)
    required_set = set(required_headers or [])

    
    has_instruction = bool(instruction)
    if has_instruction:
        ws.cell(row=1, column=1, value=instruction)
        if n_cols > 1:
            ws.merge_cells(
                start_row=1, start_column=1,
                end_row=1, end_column=n_cols,
            )
        ic = ws.cell(row=1, column=1)
        ic.font = _INSTRUCTION_FONT
        ic.fill = _INSTRUCTION_FILL
        ic.alignment = _INSTRUCTION_ALIGN
        
        n_lines = instruction.count("\n") + 1
        ws.row_dimensions[1].height = max(24, 18 * n_lines + 8)

    header_row_idx = 2 if has_instruction else 1
    data_start_row = header_row_idx + 1

    
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=header_row_idx, column=col_idx, value=header)
        cell.font = _HEADER_FONT_REQUIRED if header in required_set else _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN

    
    for row_offset, row_data in enumerate(sample_rows):
        row_idx = data_start_row + row_offset
        for col_idx, value in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = _SAMPLE_FONT

    
    for col_idx, header in enumerate(headers, start=1):
        max_w = _string_width(header)
        for row in sample_rows:
            if col_idx <= len(row):
                v = row[col_idx - 1]
                if v is not None:
                    max_w = max(max_w, _string_width(str(v)))
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = min(max(max_w + 2, 12), 36)

    
    if date_columns:
        for header in date_columns:
            if header not in headers:
                continue
            col_idx = headers.index(header) + 1
            col_letter = get_column_letter(col_idx)
            
            for row_idx in range(data_start_row, _DATA_RANGE_END + 1):
                ws.cell(row=row_idx, column=col_idx).number_format = "yyyy-mm-dd hh:mm"
            
            
            prompt_dv = DataValidation(
                type="custom",
                formula1="1",
                allow_blank=True,
                showInputMessage=True,
                promptTitle="日期格式",
                prompt="直接输入,例如:\n2026-08-22 09:00\n2026-08-22(无时间默认 0 点)\n\n留空表示无截止时间。",
                showErrorMessage=False,
            )
            prompt_dv.add(f"{col_letter}{data_start_row}:{col_letter}{_DATA_RANGE_END}")
            ws.add_data_validation(prompt_dv)

    
    if dropdowns:
        ref_ws = None
        for header, options in dropdowns.items():
            if header not in headers:
                continue
            if not options:
                continue
            col_idx = headers.index(header) + 1
            col_letter = get_column_letter(col_idx)

            joined = ",".join(options)
            if len(joined) <= 250:
                dv = DataValidation(
                    type="list",
                    formula1=f'"{joined}"',
                    allow_blank=True,
                    showErrorMessage=False,
                    errorStyle="warning",
                )
            else:
                if ref_ws is None:
                    ref_ws = wb.create_sheet(title="_options", index=1)
                    ref_ws.sheet_state = "hidden"
                ref_col_idx = 1
                while ref_ws.cell(row=1, column=ref_col_idx).value is not None:
                    ref_col_idx += 1
                ref_col_letter = get_column_letter(ref_col_idx)
                for r, opt in enumerate(options, start=1):
                    ref_ws.cell(row=r, column=ref_col_idx, value=opt)
                ref_range = (
                    f"_options!${ref_col_letter}$1:${ref_col_letter}${len(options)}"
                )
                dv = DataValidation(
                    type="list",
                    formula1=ref_range,
                    allow_blank=True,
                    showErrorMessage=False,
                    errorStyle="warning",
                )
            dv.add(f"{col_letter}{data_start_row}:{col_letter}{_DATA_RANGE_END}")
            ws.add_data_validation(dv)

    
    ws.freeze_panes = ws.cell(row=data_start_row, column=1).coordinate

    
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_xlsx_to_dicts(
    file_bytes: bytes,
    expected_headers: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    读 .xlsx → [{header: value}, ...]。

    - 读第 1 个 sheet
    - **自动找 header 行**:扫前 5 行,哪一行覆盖了 expected_headers 中的全部列名,
      就当 header 行(后续是数据)。这样模板顶部有「说明行」也能正确跳过。
    - 完全空行跳过
    - **cell.value 原始类型保留**(str / datetime / int / float / None),不强转

    Args:
        file_bytes: xlsx 二进制
        expected_headers: 必须存在的列名集合

    Returns:
        (rows, header_errors) — header_errors 非空时 rows 必为 []
    """
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception as e:
        return [], [f"无法解析 xlsx 文件: {e}"]

    ws = wb.active
    if ws is None:
        return [], ["xlsx 没有任何 sheet"]

    
    all_rows_iter = ws.iter_rows(values_only=True)
    buffer: list[tuple] = []
    expected_set = set(expected_headers)
    header_row_idx = -1
    actual_headers: list[str] = []

    for _ in range(5):
        try:
            row = next(all_rows_iter)
        except StopIteration:
            break
        buffer.append(row)
        cells = [str(v).strip() if v is not None else "" for v in row]
        if expected_set.issubset(set(cells)):
            header_row_idx = len(buffer) - 1
            actual_headers = cells
            break

    if header_row_idx < 0:
        return [], [
            f"模板表头缺失列: {sorted(expected_set)}(扫前 5 行未找到完整表头,"
            f"请确认下载的是最新版模板)"
        ]

    
    data_iter_first = buffer[header_row_idx + 1:]
    rows: list[dict[str, Any]] = []

    def _parse_row(raw_row: tuple) -> None:
        if raw_row is None:
            return
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in raw_row):
            return
        row_dict: dict[str, Any] = {}
        for col_idx, header in enumerate(actual_headers):
            v = raw_row[col_idx] if col_idx < len(raw_row) else None
            if isinstance(v, str):
                v = v.strip()
                if not v:
                    v = None
            row_dict[header] = v
        rows.append(row_dict)

    for r in data_iter_first:
        _parse_row(r)
    for r in all_rows_iter:
        _parse_row(r)

    return rows, []


def _string_width(s: str) -> int:
    """估算字符串在 Excel 显示宽度(ASCII 计 1,中日韩 / 全角计 2)。"""
    return sum(1 if ord(c) < 128 else 2 for c in s)
