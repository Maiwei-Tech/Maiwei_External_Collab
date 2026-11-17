"""Write the daily quantity and inventory to their separate existing workbooks."""
from __future__ import annotations

import re
import shutil
from copy import copy
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .dual_sources import ASIN, DualData
from .writer import excel_serial, header_date
from .xlsx_surgery import (CellWrite, InsertColumn, SurgeryError, _apply_writes, col_to_num, num_to_col,
                           rewrite_workbook, sheet_part_name, verify_insert)

PRODUCT_PATTERN = "{shop} 产品明细表.xlsx"
SALES_PATTERN = "{shop} 每日销量统计汇报.xlsx"
DAILY = "单个SKU每日单量"
DETAIL = "销量明细"
MARKETS = "分站销量明细"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MARKET_HEADERS = ("日期", "销售渠道", "ASIN", "销量", "销售额", "币种")
CELL_COL = re.compile(r"[A-Z]+")


def is_dual_shop(shop):
    return shop.sheet_name == DAILY and shop.file_pattern == SALES_PATTERN


def _shared(book):
    if "xl/sharedStrings.xml" not in book.namelist():
        return []
    return ["".join(node.text or "" for node in row.iter(NS + "t"))
            for row in ET.fromstring(book.read("xl/sharedStrings.xml"))]


def _rows(book, part, shared, wanted=None):
    with book.open(part) as source:
        for _, element in ET.iterparse(source, events=("end",)):
            if element.tag != NS + "row":
                continue
            cells = {}
            for cell in element.findall(NS + "c"):
                col = col_to_num(CELL_COL.match(cell.attrib["r"])[0])
                if wanted is not None and col not in wanted:
                    continue
                value = cell.findtext(NS + "v")
                if cell.get("t") == "s" and value is not None:
                    value = shared[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = "".join(t.text or "" for t in cell.iter(NS + "t"))
                cells[col] = value, cell.get("s"), cell.find(NS + "f") is not None
            yield int(element.attrib["r"]), cells
            element.clear()


def _value(cells, col):
    return cells.get(col, (None, None, False))[0]


def _date(value):
    try:
        return header_date(int(value))
    except (ValueError, TypeError):
        try:
            return date(*(int(i) for i in str(value).replace("-", "/").split("/")))
        except (ValueError, TypeError):
            return None


def _number(value):
    try:
        return Decimal(value) if value not in (None, "") else Decimal(0)
    except (TypeError, InvalidOperation):
        return None


def _archive(src, dst, edits):
    """Keep every untouched OOXML member, including drawings, images and external links."""
    with ZipFile(src) as before, ZipFile(dst, "w", ZIP_DEFLATED) as out:
        out.comment = before.comment
        for item in before.infolist():
            info = copy(item)
            if item.filename in edits:
                out.writestr(info, edits[item.filename])
            else:
                with before.open(item) as source, out.open(info, "w") as dest:
                    shutil.copyfileobj(source, dest, length=1024 * 1024)
        for name in set(edits) - set(before.namelist()):
            out.writestr(name, edits[name])
    with ZipFile(src) as before, ZipFile(dst) as after:
        if after.testzip() is not None or set(after.namelist()) != set(before.namelist()) | set(edits):
            raise ValueError("双表产出压缩包校验失败")
        for item in before.infolist():
            if item.filename not in edits and after.getinfo(item.filename).CRC != item.CRC:
                raise ValueError("双表改写影响了其他工作簿部件")


def write_inventory(src: Path, dst: Path, data: DualData):
    with ZipFile(src) as book:
        part = sheet_part_name(book, "日单量")
        rows = iter(_rows(book, part, _shared(book)))
        header_no, header = next(rows)
        asin = [col for col, cell in header.items() if (cell[0] or "").strip().lower() == "asin"]
        stock = [col for col, cell in header.items() if (cell[0] or "").strip() == "FBA库存"]
        if header_no != 1 or len(asin) != 1 or len(stock) != 1:
            raise ValueError("产品明细表的 ASIN 或 FBA 库存表头不唯一")
        asin_col, stock_col = asin[0], stock[0]
        writes = []
        matched = ambiguous = 0
        for number, cells in rows:
            
            if number <= header_no:
                continue
            key = _value(cells, asin_col)
            if key in data.ambiguous_inventory:
                ambiguous += 1
            if key not in data.inventory or cells.get(stock_col, (None, None, False))[2]:
                continue
            matched += 1
            if _number(_value(cells, stock_col)) != data.inventory[key] or _value(cells, stock_col) is None:
                writes.append(CellWrite(number, stock_col, data.inventory[key]))
        xml = _apply_writes(book.read(part).decode("utf-8"), writes) if writes else None
    if xml is None:
        shutil.copyfile(src, dst)
    else:
        _archive(src, dst, {part: xml.encode("utf-8")})
        expected = {write.row: write.value for write in writes}
        with ZipFile(dst) as book:
            actual = {n: _number(_value(c, stock_col))
                      for n, c in _rows(book, part, _shared(book), {stock_col}) if n in expected}
        if actual != expected:
            raise ValueError("FBA 库存读回不一致")
    return {"matched_fba": matched, "ambiguous_fba": ambiguous, "changed_inventory_cells": len(writes)}


def _daily_plan(book, shared, day, sales):
    part = sheet_part_name(book, DAILY)
    head = next(cells for n, cells in _rows(book, part, shared) if n == 2)
    asin = [col for col, cell in head.items() if (cell[0] or "").strip().lower() == "asin"]
    days = {col: value for col, cell in head.items() if (value := _date(cell[0]))}
    same_dates = [col for col, value in days.items() if value == day]
    if len(asin) != 1 or not days or len(same_dates) > 1:
        raise ValueError("单个SKU每日单量的日期列或 ASIN 布局异常")
    previous = max(days)
    same = same_dates[0] if same_dates else None
    at = same or next((col for col, value in days.items() if value > day), previous + 1)
    writes = [CellWrite(2, at, excel_serial(day), style=head[previous][1])]
    seen = set()
    for number, cells in _rows(book, part, shared, {asin[0], previous, at}):
        key = _value(cells, asin[0])
        if number < 3 or not ASIN.fullmatch(key or ""):
            continue
        if key in seen and sales.get(key, 0):
            raise ValueError("每日单量表的 ASIN 重复，无法确定写入行")
        seen.add(key)
        value = sales.get(key, 0)
        if same is not None and _number(_value(cells, same)) != value:
            raise ValueError("已有同日日期列且销量与报表不同，需核对")
        writes.append(CellWrite(number, at, value, style=cells.get(previous, (None, None, False))[1]))
    return (None if same is not None else InsertColumn(at=at, writes=writes)), len(set(sales) - seen), at > previous


def _cell(ref, value, style=None):
    attr = f' s="{style}"' if style is not None else ""
    if isinstance(value, (int, Decimal)):
        return f'<c r="{ref}"{attr}><v>{value}</v></c>'
    return f'<c r="{ref}"{attr} t="inlineStr"><is><t xml:space="preserve">{escape(str(value or ""))}</t></is></c>'


def _append_rows(xml, rows, end_row, default_bounds):
    if not rows:
        return xml
    match = re.search(r'<dimension ref="([A-Z]+\d+):([A-Z]+)(\d+)"\s*/>', xml)
    if match:
        first, last = match[1], match[2]
        xml = xml[:match.start()] + f'<dimension ref="{first}:{last}{max(end_row, int(match[3]))}"/>' + xml[match.end():]
    elif '<dimension' not in xml:
        pass
    else:
        first, last = default_bounds
        xml = re.sub(r'<dimension ref="[A-Z]+\d+"\s*/>', f'<dimension ref="{first}:{last}{end_row}"/>', xml, count=1)
    if xml.count('</sheetData>') != 1:
        raise ValueError("无法定位销量明细数据区")
    return xml.replace('</sheetData>', ''.join(rows) + '</sheetData>')


def _history(book, part, shared, day, data):
    last = 0
    existing = {}
    date_style = None
    for number, cells in _rows(book, part, shared, {3, 4, 6, 7}):
        last = number
        if number == 1:
            date_style = cells.get(3, (None, None, False))[1]
        if _date(_value(cells, 3)) != day:
            continue
        asin = _value(cells, 4)
        if asin in existing:
            raise ValueError("销量明细已有重复的日期和 ASIN")
        existing[asin] = _number(_value(cells, 6)), _number(_value(cells, 7))
    expected = {asin: (qty, data.amounts[asin]) for asin, qty in data.sales.items()}
    if existing:
        if existing != expected:
            raise ValueError("销量明细已有同日数据且和报表不同，需核对")
        return None
    rows = []
    for n, (asin, (quantity, amount)) in enumerate(sorted(expected.items()), last + 1):
        serial = excel_serial(day)
        values = (f'<c r="B{n}" t="str"><f>C{n}&amp;D{n}</f><v>{serial}{asin}</v></c>',
                  _cell(f'C{n}', serial, date_style), _cell(f'D{n}', asin),
                  _cell(f'F{n}', quantity), _cell(f'G{n}', amount))
        rows.append(f'<row r="{n}">{"".join(values)}</row>')
    if not rows:
        return None
    xml = _append_rows(book.read(part).decode("utf-8"), rows, last + len(rows), ("B1", "I"))
    
    return re.sub(r'(<autoFilter ref="[A-Z]+1:[A-Z]+)' + str(last) + '"',
                  lambda m: f'{m[1]}{last + len(rows)}"', xml, count=1)


def _order_edits(book, shared, orders):
    edits = {}
    numeric = {"quantity", "item-price", "item-tax", "shipping-price", "shipping-tax",
               "gift-wrap-price", "gift-wrap-tax", "item-promotion-discount", "ship-promotion-discount"}
    for name in ("Sheet1", "订单数据"):
        part = sheet_part_name(book, name)
        rows = _rows(book, part, shared)
        number, header = next(rows)
        columns = {col: str(value).strip() for col, (value, _, _) in header.items() if value}
        sample = next(rows, (2, {}))[1]
        rows.close()
        if number != 1 or not {"asin", "quantity", "item-price"}.issubset(columns.values()):
            raise ValueError(f"{name}订单报表表头无法识别")
        xml = book.read(part).decode("utf-8")
        match = re.search(r'(<sheetData>\s*<row\b[^>]*\br="1"[^>]*>.*?</row>)(.*?)</sheetData>', xml, re.DOTALL)
        if not match or re.search(r'<f\b|<tableParts\b|<mergeCells\b', xml):
            raise ValueError(f"{name}存在需保留的公式或表结构")
        lines = []
        for n, order in enumerate(orders, 2):
            cells = []
            for col, field in columns.items():
                value = order.get(field, "")
                if value and field in numeric:
                    value = Decimal(value)
                    if not value.is_finite():
                        raise ValueError(f"{name}订单报表金额不合法")
                cells.append(_cell(f"{num_to_col(col)}{n}", value, sample.get(col, (None, None, False))[1]))
            lines.append(f'<row r="{n}">{"".join(cells)}</row>')
        xml = xml[:match.start(2)] + "".join(lines) + xml[match.end(2):]
        last = len(orders) + 1
        xml = re.sub(r'(<(?:dimension|autoFilter) ref="[A-Z]+\d+:[A-Z]+)\d+(")',
                     lambda m: f"{m[1]}{last}{m[2]}", xml)
        edits[part] = xml.encode("utf-8")
    return edits


def _market_edits(book, shared, day, data, detail):
    try:
        part = sheet_part_name(book, MARKETS)
    except SurgeryError as exc:
        if f"没有名为「{MARKETS}」" not in str(exc):
            raise
        part = None
    _, header = next(_rows(book, detail, shared, {3, 4, 5, 6, 7}))
    styles = [header.get(col, (None, None, False))[1] for col in (3, 5, 4, 6, 7, 5)]
    edits = {}
    last, previous = 0, {}
    if part:
        for number, cells in _rows(book, part, shared):
            last = number
            if _date(_value(cells, 1)) == day:
                key = (_value(cells, 2), _value(cells, 6), _value(cells, 3))
                if key in previous:
                    raise ValueError("分站销量明细已有重复项")
                previous[key] = (_number(_value(cells, 4)), _number(_value(cells, 5)))
        if previous:
            if previous != data.markets:
                raise ValueError("分站销量明细已有同日数据且和报表不同，需核对")
            return edits
        xml = book.read(part).decode("utf-8")
        records = []
    else:
        wb, rels, types = (book.read(key).decode("utf-8") for key in
                          ("xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml"))
        if any(value.count(tag) != 1 for value, tag in ((wb,"</sheets>"),(rels,"</Relationships>"),(types,"</Types>"))):
            raise ValueError("无法增加分站销量页")
        sheet_id = max(int(s.attrib["sheetId"]) for s in ET.fromstring(wb).iter(NS + "sheet")) + 1
        rid = "rId" + str(max(int(m) for m in re.findall(r'\bId="rId(\d+)"', rels)) + 1)
        part = "xl/worksheets/dailyMarketBreakdown.xml"
        if part in book.namelist():
            raise ValueError("分站销量页名称冲突")
        edits.update({
            "xl/workbook.xml": wb.replace("</sheets>", f'<sheet name="{MARKETS}" sheetId="{sheet_id}" xmlns:r="{REL}" r:id="{rid}"/></sheets>').encode(),
            "xl/_rels/workbook.xml.rels": rels.replace("</Relationships>", f'<Relationship Id="{rid}" Type="{REL}/worksheet" Target="worksheets/dailyMarketBreakdown.xml"/></Relationships>').encode(),
            "[Content_Types].xml": types.replace("</Types>", f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>').encode(),
        })
        xml = (f'<worksheet xmlns="{NS[1:-1]}"><dimension ref="A1:F1"/>'
               '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
               '<cols><col min="1" max="3" width="17" customWidth="1"/><col min="4" max="6" width="13" customWidth="1"/></cols>'
               '<sheetData></sheetData></worksheet>')
        records = [MARKET_HEADERS]
    records.extend((excel_serial(day), channel, asin, quantity, amount, currency)
                   for (channel, currency, asin), (quantity, amount) in sorted(data.markets.items()))
    rows = [f'<row r="{n}">{"".join(_cell(f"{col}{n}", value, style) for col, value, style in zip("ABCDEF", record, styles))}</row>'
            for n, record in enumerate(records, last + 1)]
    edits[part] = _append_rows(xml, rows, last + len(rows), ("A1", "F")).encode()
    return edits


def write_sales(src: Path, dst: Path, day: date, data: DualData):
    with ZipFile(src) as book:
        shared = _shared(book)
        plan, missing, is_latest = _daily_plan(book, shared, day, data.sales)
    intermediate = dst.with_suffix(".date.xlsx")
    try:
        base = src
        if plan is not None:
            old_xml = rewrite_workbook(src, intermediate, DAILY, plan)
            verify_insert(src, intermediate, DAILY, plan, src_sheet_xml=old_xml)
            base = intermediate
        with ZipFile(base) as book:
            shared = _shared(book)
            detail = sheet_part_name(book, DETAIL)
            history = _history(book, detail, shared, day, data)
            edits = _market_edits(book, shared, day, data, detail)
            if history is not None:
                edits[detail] = history.encode("utf-8")
            if is_latest and data.orders is not None:
                edits.update(_order_edits(book, shared, data.orders))
        if edits:
            _archive(base, dst, edits)
        else:
            shutil.copyfile(base, dst)
        with ZipFile(dst) as book:
            shared = _shared(book)
            remaining, _, _ = _daily_plan(book, shared, day, data.sales)
            if remaining is not None:
                raise ValueError("每日单量日期列读回缺失")
            detail = sheet_part_name(book, DETAIL)
            if data.sales and _history(book, detail, shared, day, data) is not None:
                raise ValueError("销量明细读回缺失")
            if data.markets and _market_edits(book, shared, day, data, detail):
                raise ValueError("分站销量明细读回缺失")
            if is_latest and data.orders is not None:
                for name in ("Sheet1", "订单数据"):
                    part = sheet_part_name(book, name)
                    if sum(1 for _ in _rows(book, part, shared, set())) != len(data.orders) + 1:
                        raise ValueError(f"{name}订单行数读回不一致")
    finally:
        intermediate.unlink(missing_ok=True)
    return {"sales_asins": len(data.sales), "sales_qty": sum(data.sales.values()),
            "sales_detail_rows": len(data.sales), "market_detail_rows": len(data.markets),
            "unmatched_sales_asins": missing, "inserted_date": plan is not None,
            "changed_sales_workbook": plan is not None or bool(edits)}
