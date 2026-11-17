"""See the collaboration README for environment and data scope."""

import os
import shutil
import signal
import subprocess
import tempfile
import threading
from copy import copy
from pathlib import Path

XLS_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
XLSX_MAGIC = b'PK\x03\x04'
SOFFICE_TIMEOUT = 120

_convert_lock = threading.Lock()


class ConvertError(RuntimeError):
    """转换失败（没装 LibreOffice、超时、转不出文件）。不是提交人的问题，按可重试处理。"""


def is_xls(content):
    return content[:8] == XLS_MAGIC


def is_xlsx(content):
    return content[:4] == XLSX_MAGIC


INSTALL_HINT = 'sudo apt install --no-install-recommends libreoffice-calc'


def find_soffice(soffice='soffice'):
    found = shutil.which(soffice)
    if found:
        return found
    if os.path.isfile(soffice) and os.access(soffice, os.X_OK):
        return soffice
    raise ConvertError('找不到 LibreOffice（%s）。174 上要装表格组件：%s' % (soffice, INSTALL_HINT))


def calc_missing(exe):
    """装了 LibreOffice 但没装表格组件 Calc（174 原先只装了 Impress 就是这样）。判断不了时返回 False。

    这时 soffice 不报错、退出码 0，只打一句「source file could not be loaded」，看不出原因。
    """
    program = Path(os.path.realpath(exe)).parent
    if not (program / 'soffice.bin').exists():
        return False
    return not any(program.glob('libsclo.so*')) and not any(program.glob('sclo.dll'))


def xls_to_xlsx(content, soffice='soffice', timeout=SOFFICE_TIMEOUT):
    """返回 .xlsx 的字节。每次用一个临时的 LibreOffice 配置目录，互不干扰，用完即删。"""
    exe = find_soffice(soffice)
    if calc_missing(exe):
        raise ConvertError('LibreOffice 没装表格组件 Calc，转不了 .xls：%s' % INSTALL_HINT)
    with _convert_lock, tempfile.TemporaryDirectory(prefix='stock_lo_') as tmp:
        source = Path(tmp) / 'plan.xls'
        source.write_bytes(content)
        env = dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', HOME=tmp)
        command = [exe, '--headless', '--norestore', '--nolockcheck',
                   '-env:UserInstallation=' + Path(tmp, 'profile').as_uri(),
                   '--convert-to', 'xlsx', '--outdir', tmp, str(source)]
        kwargs = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.STDOUT, 'env': env}
        if hasattr(os, 'killpg'):
            kwargs['start_new_session'] = True   
        try:
            process = subprocess.Popen(command, **kwargs)
        except OSError as exc:
            raise ConvertError('LibreOffice 启动失败：%s' % exc) from None
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(process)
            raise ConvertError('LibreOffice 转换超过 %d 秒还没完成，已停止。' % timeout) from None
        target = Path(tmp) / 'plan.xlsx'
        if process.returncode != 0 or not target.is_file():
            said = (output or b'').decode('utf-8', 'replace').strip()[-300:]
            raise ConvertError('LibreOffice 没能转出 .xlsx（退出码 %s）%s' % (process.returncode, '：' + said if said else '。'))
        return target.read_bytes()


def _kill(process):
    try:
        if hasattr(os, 'killpg'):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except OSError:
        pass
    try:
        process.communicate(timeout=10)
    except (subprocess.SubprocessError, OSError):
        pass




def restore_from_xls(wb, content):
    """对照原 .xls 修补转换结果（openpyxl 工作簿，需用 rich_text=True 载入）：
    当前工作表、冻结窗格、缩放、每格字体名和富文本分段。"""
    import xlrd

    book = xlrd.open_workbook(file_contents=content, formatting_info=True)
    _restore_default_font(wb, book)
    selected = None
    for index in range(book.nsheets):
        sheet = book.sheet_by_index(index)
        if sheet.name not in wb.sheetnames:
            continue
        ws = wb[sheet.name]
        _restore_view(ws, sheet)
        _restore_fonts(ws, sheet, book)
        if selected is None and sheet.sheet_selected:
            selected = sheet.name
    if selected is not None:
        
        wb.active = wb.sheetnames.index(selected)
        for ws in wb.worksheets:
            ws.sheet_view.tabSelected = ws.title == selected


def _restore_default_font(wb, book):
    """See the collaboration README for environment and data scope."""
    from openpyxl.utils.indexed_list import IndexedList

    if not book.font_list or not len(wb._fonts):
        return
    original = book.font_list[0]
    fonts = list(wb._fonts)
    first = copy(fonts[0])
    first.name = original.name
    if original.height:
        first.sz = original.height / 20
    fonts[0] = first
    wb._fonts = IndexedList(fonts)   
    for style in wb._named_styles:
        if style.builtinId == 0:     
            normal = copy(style.font)
            normal.name = first.name
            normal.sz = first.sz
            style.font = normal


def _restore_view(ws, sheet):
    from openpyxl.utils import get_column_letter

    rows, cols = sheet.horz_split_pos or 0, sheet.vert_split_pos or 0
    if sheet.panes_are_frozen and (rows or cols):
        ws.freeze_panes = '%s%d' % (get_column_letter(cols + 1), rows + 1)
        first_row = max(sheet.horz_split_first_visible or 0, rows)
        first_col = max(sheet.vert_split_first_visible or 0, cols)
        if ws.sheet_view.pane is not None:
            ws.sheet_view.pane.topLeftCell = '%s%d' % (get_column_letter(first_col + 1), first_row + 1)
    zoom = sheet.cooked_normal_view_mag_factor
    if isinstance(zoom, int) and 10 <= zoom <= 400 and zoom != 100:
        ws.sheet_view.zoomScale = zoom
        ws.sheet_view.zoomScaleNormal = zoom


def _restore_fonts(ws, sheet, book):
    from openpyxl.cell.rich_text import CellRichText

    fonts = book.font_list
    for (row, col), cell in list(ws._cells.items()):
        r, c = row - 1, col - 1
        if r >= sheet.nrows or c >= sheet.ncols:
            continue
        base = fonts[book.xf_list[sheet.cell_xf_index(r, c)].font_index]
        if cell.font is not None and cell.font.name != base.name:
            font = copy(cell.font)
            font.name = base.name
            cell.font = font
        value = cell.value
        if not isinstance(value, (str, CellRichText)):
            continue
        original = sheet.cell_value(r, c)
        if not isinstance(original, str) or str(value) != original:
            continue   
        runs = sheet.rich_text_runlist_map.get((r, c))
        if runs:
            cell.value = _rich_text(original, runs, fonts, base, book)
        elif isinstance(value, CellRichText):
            cell.value = original   


def _rich_text(text, runs, fonts, base, book):
    """按原表的分段（[(起始字符, 字体序号)]）重建富文本；第一段之前用格子本身的字体。"""
    from openpyxl.cell.rich_text import CellRichText, TextBlock

    bounds = sorted((max(0, offset), font_index) for offset, font_index in runs)
    parts, points = [], [(0, None)] + [(o, f) for o, f in bounds if o < len(text)]
    for i, (start, font_index) in enumerate(points):
        end = points[i + 1][0] if i + 1 < len(points) else len(text)
        if end <= start:
            continue
        font = base if font_index is None or font_index >= len(fonts) else fonts[font_index]
        parts.append(TextBlock(_inline_font(font, book), text[start:end]))
    return CellRichText(parts) if parts else text


_UNDERLINE = {1: 'single', 2: 'double', 0x21: 'singleAccounting', 0x22: 'doubleAccounting'}
_ESCAPEMENT = {1: 'superscript', 2: 'subscript'}


def _inline_font(font, book):
    from openpyxl.cell.text import InlineFont
    from openpyxl.styles.colors import Color

    rgb = book.colour_map.get(font.colour_index)
    
    bold = (font.weight or 400) >= 700 or bool(font.bold)
    return InlineFont(
        rFont=font.name, sz=font.height / 20 if font.height else None,
        b=bold or None, i=bool(font.italic) or None, strike=bool(font.struck_out) or None,
        u=_UNDERLINE.get(font.underline_type), vertAlign=_ESCAPEMENT.get(font.escapement),
        color=Color(rgb='FF%02X%02X%02X' % tuple(rgb)) if rgb else None,
    )
