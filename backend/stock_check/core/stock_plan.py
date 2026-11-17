"""See the collaboration README for environment and data scope."""

from stock_check.timing import timed

import re
import warnings
from copy import copy
from dataclasses import dataclass
from io import BytesIO

import openpyxl
from openpyxl.cell.cell import MergedCell
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.styles import PatternFill
from openpyxl.styles.borders import Border, Side
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries
from openpyxl.worksheet.formula import ArrayFormula

SKU_HEADER = 'SKU'
REMARK_MARK = '备注'
BOX_MARK = '货箱参数'   
QTY_HEADER = '配货数量'
PLAN_HEADER = '计划发货数量'
INV_HEADER = '可用库存'
TRANSIT_HEADER = '在途'
TOTAL_HEADER = '实际发货数量'   
YELLOW = PatternFill(fill_type='solid', fgColor='FFFFFF00')
MAX_COL = 16384   


class PlanFormatError(ValueError):
    """The workbook does not follow the shipping-plan layout."""


@dataclass
class PlanLayout:
    store: str                        
    header_row: int
    qty_col: int                      
    inv_col: int | None               
    sku_rows: list                    
    transit_col: int | None = None    


def locate(text, last_row, last_col):
    """``text(row, col)`` returns cell text (1-based).

    SKU rows start below the first A-column cell equal to 「SKU」 and end before
    the first A-column cell containing 「备注」 or 「货箱参数」; the new columns go
    left of 「配货数量」.
    """
    def cell(row, col):
        return (text(row, col) or '').strip()

    store = cell(3, 1)
    header = next((r for r in range(1, last_row + 1) if cell(r, 1) == SKU_HEADER), None)
    if header is None:
        raise PlanFormatError('A 列里找不到「SKU」表头')
    remark = next((r for r in range(header + 1, last_row + 1)
                   if REMARK_MARK in cell(r, 1) or BOX_MARK in cell(r, 1)), None)
    if remark is None:
        raise PlanFormatError('SKU 表头下面找不到「备注」或「货箱参数」行，不知道 SKU 列表在哪结束')
    heads = {c: cell(header, c) for c in range(1, last_col + 1)}
    qty = next((c for c, value in heads.items() if value == QTY_HEADER), None)
    if qty is None:
        raise PlanFormatError('第 %d 行（表头）里找不到「%s」' % (header, QTY_HEADER))
    inv = next((c for c, value in heads.items() if value == INV_HEADER), None)
    transit = next((c for c, value in heads.items() if value == TRANSIT_HEADER), None)
    rows = ((r, cell(r, 1)) for r in range(header + 1, remark))
    return PlanLayout(store, header, qty, inv, [(r, sku) for r, sku in rows if sku], transit)


def column_letter(col):
    letters = ''
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return letters




_CELL = re.compile(r'(\$?)([A-Za-z]{1,3})(\$?)(\d+)')
_COLUMN = re.compile(r'(\$?)([A-Za-z]{1,3})')
_SHEET = re.compile(r"^(?P<sheet>'(?:[^']|'')+'|[^'!]+)!(?P<ref>.+)$")


def _col(letters, idx):
    col = column_index_from_string(letters.upper())
    if col > MAX_COL:
        return None   
    
    return get_column_letter(min(col + 1, MAX_COL) if col >= idx else col)


def shift_ref(ref, idx):
    """Where ``ref`` points after inserting a column left of column ``idx`` (1-based)."""
    parts = ref.split(':')
    if len(parts) == 1:
        match = _CELL.fullmatch(ref)
        if match and (col := _col(match[2], idx)):
            return '%s%s%s%s' % (match[1], col, match[3], match[4])
        return ref
    if len(parts) != 2:
        return ref
    first, second = parts
    for pattern, fmt in ((_CELL, '{}{}{}{}'), (_COLUMN, '{}{}')):
        ma, mb = pattern.fullmatch(first), pattern.fullmatch(second)
        if ma and mb:
            ca, cb = _col(ma[2], idx), _col(mb[2], idx)
            if not (ca and cb):
                return ref
            ga, gb = list(ma.groups()), list(mb.groups())
            ga[1], gb[1] = ca, cb
            return '%s:%s' % (fmt.format(*ga), fmt.format(*gb))
    return ref


def _sheet_title(token):
    return token[1:-1].replace("''", "'") if token.startswith("'") else token


def shift_formula(formula, idx, title, own):
    """Shift references to sheet ``title``; ``own`` means unqualified references count too."""
    if not isinstance(formula, str) or len(formula) < 2 or not formula.startswith('='):
        return formula
    tokens = Tokenizer(formula)
    changed = False
    for token in tokens.items:
        if token.type != Token.OPERAND or token.subtype != Token.RANGE:
            continue
        match = _SHEET.match(token.value)
        sheet, ref = (match['sheet'], match['ref']) if match else (None, token.value)
        if (sheet is None and own) or (sheet is not None and _sheet_title(sheet) == title):
            new = shift_ref(ref, idx)
            if new != ref:
                token.value = '%s!%s' % (sheet, new) if sheet else new
                changed = True
    return tokens.render() if changed else formula


def _shift_expr(expr, idx, title, own):
    """Conditional formats, validations and names store formulas without the leading '='."""
    if not expr:
        return expr
    return shift_formula('=' + expr, idx, title, own)[1:]


def _shift_sqref(sqref, idx):
    return ' '.join(shift_ref(part, idx) for part in str(sqref).split())




def insert_column(ws, idx):
    """Insert an empty column left of ``idx`` with the same effect as Excel/WPS."""
    if ws.tables:
        raise NotImplementedError('表格里有 Excel「表」对象（Ctrl+T 建的那种），暂不支持插列')
    wb, title = ws.parent, ws.title
    ws.insert_cols(idx)

    merged = list(ws.merged_cells.ranges)   
    for rng in merged:
        if rng.min_col >= idx:
            rng.shift(col_shift=1)
        elif rng.max_col >= idx:
            rng.expand(right=1)
    ws.merged_cells.ranges = set(merged)

    dims = list(ws.column_dimensions.values())
    ws.column_dimensions.clear()
    for dim in dims:
        dim.reindex()
        lo, hi = dim.min, dim.max
        if lo >= MAX_COL:
            continue
        if lo >= idx:
            lo, hi = lo + 1, min(hi + 1, MAX_COL)
        elif hi >= idx:
            hi = min(hi + 1, MAX_COL)
        dim.index, dim.min, dim.max = get_column_letter(lo), lo, hi
        ws.column_dimensions[dim.index] = dim

    
    for sheet in wb.worksheets:
        own = sheet is ws
        for cell in list(sheet._cells.values()):
            if cell.data_type != 'f':
                continue
            if isinstance(cell.value, ArrayFormula):
                cell.value.text = shift_formula(cell.value.text, idx, title, own)
                if own:
                    cell.value.ref = shift_ref(cell.value.ref, idx)
            elif isinstance(cell.value, str):
                cell.value = shift_formula(cell.value, idx, title, own)

    formats = ConditionalFormattingList()
    for cf in ws.conditional_formatting:
        sqref = _shift_sqref(cf.sqref, idx)
        for rule in cf.rules:
            rule.formula = [_shift_expr(f, idx, title, True) for f in (rule.formula or [])]
            formats.add(sqref, rule)
    ws.conditional_formatting = formats

    for dv in ws.data_validations.dataValidation:
        dv.sqref = _shift_sqref(dv.sqref, idx)
        dv.formula1 = _shift_expr(dv.formula1, idx, title, True)
        dv.formula2 = _shift_expr(dv.formula2, idx, title, True)

    for name in wb.defined_names.values():
        name.attr_text = _shift_expr(name.attr_text, idx, title, False)
    for sheet in wb.worksheets:
        for name in sheet.defined_names.values():
            name.attr_text = _shift_expr(name.attr_text, idx, title, False)
    if ws.print_area:
        ws.print_area = _shift_expr(ws.print_area, idx, title, False)
    if ws.print_title_cols:
        ws.print_title_cols = shift_ref(ws.print_title_cols, idx)

    auto_filter = ws.auto_filter
    if auto_filter.ref:
        first_col = range_boundaries(auto_filter.ref)[0]
        auto_filter.ref = shift_ref(auto_filter.ref, idx)
        for column in auto_filter.filterColumn:
            if first_col + column.colId >= idx:
                column.colId += 1
        if auto_filter.sortState is not None and auto_filter.sortState.ref:
            auto_filter.sortState.ref = shift_ref(auto_filter.sortState.ref, idx)

    if ws.freeze_panes and shift_ref(ws.freeze_panes, idx) != ws.freeze_panes:
        ws.freeze_panes = shift_ref(ws.freeze_panes, idx)
    for view in ws.views.sheetView:
        if view.topLeftCell:
            view.topLeftCell = shift_ref(view.topLeftCell, idx)
        if view.pane is not None and view.pane.topLeftCell:
            view.pane.topLeftCell = shift_ref(view.pane.topLeftCell, idx)
        for selection in view.selection:
            if selection.activeCell:
                selection.activeCell = shift_ref(selection.activeCell, idx)
            if selection.sqref:
                selection.sqref = _shift_sqref(selection.sqref, idx)

    for cell in list(ws._cells.values()):
        if cell.hyperlink is not None:
            cell.hyperlink.ref = cell.coordinate

    _format_new_column(ws, idx)


def _format_new_column(ws, idx):
    """Style the new cells the way WPS does (rules derived from WPS output):

    - inside a widened merge: copy the right neighbour in the same merge
    - otherwise font/fill/alignment/number format from the left neighbour, or from
      the top-left cell of the merge the left neighbour belongs to
    - borders from the left neighbour, but a right border only when the right
      neighbour also has a left border
    """
    def merge_at(row, col):
        return next((m for m in ws.merged_cells.ranges
                     if m.min_row <= row <= m.max_row and m.min_col <= col <= m.max_col), None)

    for row in range(1, ws.max_row + 1):
        left = ws._cells.get((row, idx - 1)) if idx > 1 else None
        right = ws._cells.get((row, idx + 1))
        if merge_at(row, idx) is not None:
            if right is not None:
                cell = MergedCell(ws, row=row, column=idx)
                cell._style = copy(right._style)
                ws._cells[(row, idx)] = cell
            continue
        if left is None and right is None:
            continue
        cell = ws.cell(row, idx)
        left_merge = merge_at(row, idx - 1) if left is not None else None
        source = ws._cells.get((left_merge.min_row, left_merge.min_col)) if left_merge else left
        if source is not None:
            cell._style = copy(source._style)
        border = left.border.copy() if left is not None else Border()
        right_has_left = right is not None and right.border.left is not None and right.border.left.style
        if not right_has_left:
            border.right = Side()
        cell.border = border




def _norm(value):
    return ''.join(str(value or '').split())


class PlanWorkbook:
    def __init__(self, content, prepare=None):
        """``prepare(wb)`` runs before the active sheet is picked (used to repair a converted .xls)."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            self.wb = openpyxl.load_workbook(BytesIO(content), rich_text=True)
        
        self.load_warnings = sorted({str(w.message) for w in caught if issubclass(w.category, UserWarning)})
        if prepare is not None:
            prepare(self.wb)
        self.ws = self.wb.active   
        self.last_row, self.last_col = self.ws.max_row, self.ws.max_column

    def text(self, row, col):
        cell = self.ws._cells.get((row, col))   
        value = None if cell is None else cell.value
        if value is None:
            return ''
        if isinstance(value, float) and value.is_integer():
            return str(int(value))   
        return str(value)             

    def plan_quantities(self, layout):
        """``{row: planned quantity}`` from the 「计划发货数量」 column; empty when it is missing."""
        col = next((c for c in range(1, self.last_col + 1) if PLAN_HEADER in _norm(self.text(layout.header_row, c))),
                   None)
        if col is None:
            return {}
        result = {}
        for row, _ in layout.sku_rows:
            try:
                result[row] = int(float(self.text(row, col) or 0))
            except ValueError:
                result[row] = 0
        return result

    def write_inventory(self, layout, available, transit):
        """Write both columns and return ``(inventory_col, transit_col)``.

        Missing columns are inserted: 「可用库存」 left of 「配货数量」, 「在途」 right next to it.
        Existing ones are reused, so running twice never adds more columns.
        """
        head = layout.header_row
        inv, tr = layout.inv_col, layout.transit_col
        if inv is None:
            at = tr if tr is not None else layout.qty_col
            insert_column(self.ws, at)
            inv = at
            if tr is not None and tr >= at:
                tr += 1
            self.ws.cell(head, inv).value = INV_HEADER
        if tr is None:
            tr = inv + 1
            insert_column(self.ws, tr)
            self.ws.cell(head, tr).value = TRANSIT_HEADER
        for col, values in ((inv, available), (tr, transit)):
            self._highlight_header(head, col)
            for row, value in values.items():
                self.ws.cell(row, col).value = value
        return inv, tr

    def _highlight_header(self, row, col):
        total = next((c for c in self.ws[row] if TOTAL_HEADER in _norm(c.value)), None)
        has_fill = total is not None and total.fill is not None and total.fill.fill_type
        self.ws.cell(row, col).fill = total.fill.copy() if has_fill else YELLOW

    @timed('workbook')
    def to_bytes(self):
        buffer = BytesIO()
        self.wb.save(buffer)
        return buffer.getvalue()
