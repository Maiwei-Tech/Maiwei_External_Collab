"""后台完整读飞书，短事务替换异常镜像；库存查询不访问飞书。"""
from __future__ import annotations

from datetime import UTC, datetime
import math
import re
from urllib.parse import quote, urlencode

from openpyxl.utils.datetime import from_excel
from sqlalchemy import delete

from logistics_analysis.feishu_read import SheetReader
from stock_check.exception_models import StockExceptionRecord, StockExceptionSyncState
from stock_check.exception_sources import NEW_PRODUCT_SOURCE

DEFAULT_INTERVAL_MINUTES = 5
DEFAULT_STALE_MINUTES = 15
SOURCE_TOKEN = NEW_PRODUCT_SOURCE.source_token
SHEET_ID = NEW_PRODUCT_SOURCE.sheet_id
SOURCE_URL = NEW_PRODUCT_SOURCE.source_url
MAX_SOURCE_ROWS = 50_000
MAX_ROWS_PER_READ = 5000
HEADER_ROW = NEW_PRODUCT_SOURCE.header_row
LAST_COLUMN = "V"
HEADERS = dict(NEW_PRODUCT_SOURCE.headers)


class ExceptionSnapshotError(ValueError):
    """来源结构或完整性与约定不符，保留已有镜像。"""


def normalize_purchase_order(value):
    return _text(value).strip().upper()


def source_link(row, *, source=NEW_PRODUCT_SOURCE):
    return source.source_url + "?" + urlencode({"sheet": source.sheet_id, "range": f"A{row}:V{row}"})


def _text(cell):
    if cell is None:
        return ""
    
    
    if isinstance(cell, list):
        return "".join(_text(part) for part in cell).strip()
    if isinstance(cell, dict):
        if cell.get("type") not in ("text", "url") or not isinstance(cell.get("text"), str):
            raise ExceptionSnapshotError("unsupported_cell")
        return cell["text"]
    if isinstance(cell, bool) or not isinstance(cell, (str, int, float)):
        raise ExceptionSnapshotError("unsupported_cell")
    return str(cell).strip()


def _display_text(cell):
    """描述/处理结果允许原生单元格图片；只保留安全文字和原行入口。"""
    if isinstance(cell, list):
        return "".join(_display_text(part) for part in cell).strip()
    if isinstance(cell, dict) and cell.get("type") == "embed-image":
        if (not isinstance(cell.get("fileToken"), str) or not isinstance(cell.get("link"), str)
                or not isinstance(cell.get("text"), str)
                or type(cell.get("height")) is not int or type(cell.get("width")) is not int):
            raise ExceptionSnapshotError("unsupported_cell")
        return "含图片，请查看原记录"
    return _text(cell)


def _date_text(cell):
    if not isinstance(cell, bool) and isinstance(cell, (int, float)):
        if not 0 < cell < 2_958_466 or not math.isfinite(cell):
            return ""
        try:
            date = from_excel(cell)
        except (ValueError, OverflowError):
            return ""
        return date.date().isoformat() if isinstance(date, datetime) else ""
    return _text(cell)[:64]


def _quantity(cell):
    if isinstance(cell, (list, dict)):
        try:
            cell = _text(cell)
        except ExceptionSnapshotError:
            return None, "invalid"
    if cell is None or isinstance(cell, str) and not cell.strip():
        return None, "missing"
    if isinstance(cell, bool):
        return None, "invalid"
    if isinstance(cell, str):
        raw = cell.strip()
        if not re.fullmatch(r"[0-9]+", raw):
            return None, "invalid"
        number = int(raw)
    elif isinstance(cell, (int, float)):
        if cell < 0 or cell > 2_147_483_647 or not math.isfinite(cell) or int(cell) != cell:
            return None, "invalid"
        number = int(cell)
    else:
        return None, "invalid"
    return (number, "present") if number <= 2_147_483_647 else (None, "invalid")


def _merges(merges, row_count, source):
    """v3 索引为 0 基、闭区间；只接受元数据，不猜测空格的继承。"""
    if not isinstance(merges, list):
        raise ExceptionSnapshotError("missing_merge_metadata")
    selected = {}
    for merge in merges:
        try:
            first, last = merge["start_row_index"], merge["end_row_index"]
            left, right = merge["start_column_index"], merge["end_column_index"]
        except (TypeError, KeyError):
            raise ExceptionSnapshotError("invalid_merge_metadata") from None
        if any(type(value) is not int for value in (first, last, left, right)):
            raise ExceptionSnapshotError("invalid_merge_metadata")
        if first < 0 or last < first or last >= row_count or left < 0 or right < left:
            raise ExceptionSnapshotError("invalid_merge_metadata")
        if left != right or left not in dict(source.headers) or last == first:
            continue
        if first < source.header_row:
            continue
        for row in range(first, last + 1):
            if (row, left) in selected:
                raise ExceptionSnapshotError("overlapping_merge_metadata")
            selected[row, left] = (first, last)
    return selected


def parse_sheet_snapshot(values, *, row_count, merges, snapshot_time=None, source=NEW_PRODUCT_SOURCE):
    """保留每一条真实行；合并不良总数不复制成各 SKU 不良件数。"""
    if type(row_count) is not int or not source.header_row < row_count <= MAX_SOURCE_ROWS:
        raise ExceptionSnapshotError("invalid_row_count")
    if not isinstance(values, list) or len(values) < source.header_row or len(values) > row_count:
        raise ExceptionSnapshotError("invalid_values")
    if any(not isinstance(row, list) or len(row) > 22 for row in values):
        raise ExceptionSnapshotError("invalid_values")
    headers = values[source.header_row - 1]
    if any(index >= len(headers) or _text(headers[index]) != header for index, header in source.headers):
        raise ExceptionSnapshotError("header_changed")
    positions = _merges(merges, row_count, source)
    snapshot_time = snapshot_time or datetime.now(UTC)

    def cell(row, column, *, inherit=False):
        if inherit and (row, column) in positions:
            row = positions[row, column][0]
        return values[row][column] if row < len(values) and column < len(values[row]) else None

    records = []
    for row in range(source.header_row, len(values)):
        
        if not any(cell(row, col) is not None and cell(row, col) != ""
                   for col in (4, 5, 6, 7, 8, source.handling_result_column, 20)):
            continue
        combo_sku = _text(cell(row, 4, inherit=True)).strip()
        sku = _text(cell(row, 5, inherit=True)).strip()
        purchase_order = normalize_purchase_order(cell(row, 8, inherit=True))
        if any(len(value) > 255 for value in (combo_sku, sku, purchase_order)):
            raise ExceptionSnapshotError("identity_too_long")
        quantity_scope, quantity_range, merged_quantity = "row", "", None
        quantity, quantity_status = _quantity(cell(row, 7))
        if (row, 7) in positions:
            first, last = positions[row, 7]
            merged_quantity, quantity_status = _quantity(cell(first, 7))
            quantity, quantity_scope = None, "merged"
            quantity_range = f"H{first + 1}:H{last + 1}"
        records.append({
            "source_id": source.source_id, "source_row": row + 1, "sku": sku, "combo_sku": combo_sku,
            "purchase_order": purchase_order, "bad_quantity": quantity,
            "quantity_status": quantity_status, "quantity_scope": quantity_scope,
            "merged_bad_quantity": merged_quantity, "quantity_range": quantity_range,
            "detail": _display_text(cell(row, 6, inherit=True)),
            "handling_result": _display_text(cell(row, source.handling_result_column, inherit=True)),
            "handling_date": _date_text(cell(row, source.handling_date_column, inherit=True)),
            "replenishment": _text(cell(row, 20, inherit=True))[:64],
            "source_url": source_link(row + 1, source=source), "source_snapshot_time": snapshot_time,
        })
    if not records:
        raise ExceptionSnapshotError("empty_source")
    return records


def read_sheet_snapshot(reader, *, source=NEW_PRODUCT_SOURCE):
    """读元数据和完整 A:V；响应 range 必须覆盖所请求区域，尾部空行可省略。"""
    source_token, sheet_id = source.source_token, source.sheet_id

    def source_revision():
        body = reader._request("GET", f"/sheets/v2/spreadsheets/{source_token}/metainfo")
        revision = ((body.get("data") or {}).get("properties") or {}).get("revision")
        if type(revision) is not int or revision < 0:
            raise ExceptionSnapshotError("missing_source_revision")
        return revision

    revision = source_revision()
    metadata = reader._request("GET", f"/sheets/v3/spreadsheets/{source_token}/sheets/query")
    sheets = (metadata.get("data") or {}).get("sheets")
    if not isinstance(sheets, list):
        raise ExceptionSnapshotError("invalid_sheet_metadata")
    matches = [sheet for sheet in sheets if isinstance(sheet, dict) and sheet.get("sheet_id") == sheet_id]
    if len(matches) != 1:
        raise ExceptionSnapshotError("missing_sheet")
    sheet = matches[0]
    row_count = (sheet.get("grid_properties") or {}).get("row_count")
    if type(row_count) is not int or not source.header_row < row_count <= MAX_SOURCE_ROWS:
        raise ExceptionSnapshotError("invalid_row_count")
    if (sheet.get("grid_properties") or {}).get("column_count", 0) < 22:
        raise ExceptionSnapshotError("invalid_column_count")
    values = []
    for first in range(1, row_count + 1, MAX_ROWS_PER_READ):
        last = min(first + MAX_ROWS_PER_READ - 1, row_count)
        requested = f"{sheet_id}!A{first}:{LAST_COLUMN}{last}"
        body = reader._request("GET", f"/sheets/v2/spreadsheets/{source_token}/values_batch_get"
                               f"?ranges={quote(requested, safe='!:')}&valueRenderOption=UnformattedValue")
        ranges = (body.get("data") or {}).get("valueRanges")
        if not isinstance(ranges, list) or len(ranges) != 1 or not isinstance(ranges[0], dict):
            raise ExceptionSnapshotError("incomplete_ranges")
        region = ranges[0]
        if (body["data"].get("revision") != revision or type(body["data"].get("revision")) is not int
                or region.get("revision") != revision or type(region.get("revision")) is not int):
            raise ExceptionSnapshotError("source_changed")
        chunk = region.get("values")
        if region.get("range") != requested or not isinstance(chunk, list) or len(chunk) > last - first + 1:
            raise ExceptionSnapshotError("incomplete_range")
        if any(not isinstance(row, list) or len(row) > 22 for row in chunk):
            raise ExceptionSnapshotError("invalid_values")
        values.extend(chunk)
        
        values.extend([[] for _ in range(last - first + 1 - len(chunk))])
    if source_revision() != revision:
        raise ExceptionSnapshotError("source_changed")
    return parse_sheet_snapshot(values, row_count=row_count, merges=sheet.get("merges"), source=source)


def replace_snapshot(session_factory, records, *, source=NEW_PRODUCT_SOURCE):
    """读表完成才开数据库事务，成功镜像与状态在同一次提交。"""
    if not records:
        raise ExceptionSnapshotError("empty_snapshot")
    if any(record.get("source_id", 1) != source.source_id for record in records):
        raise ExceptionSnapshotError("mixed_sources")
    stamp = records[0]["source_snapshot_time"]
    with session_factory() as db:
        try:
            state = db.get(StockExceptionSyncState, source.source_id)
            if state is None:
                state = StockExceptionSyncState(id=source.source_id, source_token=source.source_token,
                                               sheet_id=source.sheet_id,
                                               revision=0)
                db.add(state)
            db.execute(delete(StockExceptionRecord).where(StockExceptionRecord.source_id == source.source_id))
            db.add_all(StockExceptionRecord(**record) for record in records)
            state.source_token, state.sheet_id, state.status = source.source_token, source.sheet_id, "ready"
            state.revision += 1
            state.last_success_at, state.updated_at, state.last_error = stamp, stamp, None
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {"source_id": source.source_id, "records": len(records), "synced_at": stamp.isoformat()}


def record_sync_error(session_factory, error, *, source=NEW_PRODUCT_SOURCE):
    with session_factory() as db:
        state = db.get(StockExceptionSyncState, source.source_id)
        if state is None:
            state = StockExceptionSyncState(id=source.source_id, source_token=source.source_token,
                                           sheet_id=source.sheet_id,
                                           revision=0)
            db.add(state)
        state.status = "error"
        
        state.last_error = type(error).__name__
        state.updated_at = datetime.now(UTC)
        db.commit()


def sync_sheet(session_factory, *, reader=None, credentials=None, source=NEW_PRODUCT_SOURCE):
    own_reader = reader is None
    try:
        if own_reader:
            credentials = credentials or {}
            reader = SheetReader(credentials.get("app_id", ""), credentials.get("app_secret", ""),
                                 budget_seconds=60)
        return replace_snapshot(session_factory, read_sheet_snapshot(reader, source=source), source=source)
    except Exception as error:
        record_sync_error(session_factory, error, source=source)
        raise
    finally:
        if own_reader and reader is not None:
            reader._http.close()
