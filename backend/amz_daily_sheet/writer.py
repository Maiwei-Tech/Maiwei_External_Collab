"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime as _dt
import logging
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .value_reader import load_value_workbook

from .xlsx_surgery import (
    CellWrite,
    InsertColumn,
    SurgeryError,
    num_to_col,
    rewrite_workbook,
    verify_insert,
    sheet_part_name,
    _read_sheet_xml,
    _needs_ref_normalization,
    _normalized_copy,
)

logger = logging.getLogger(__name__)


SHEET_NAME = "日单量"
HEADER_ROW = 2
FIRST_DATA_ROW = 3

SUM_LAST_ROW = 999
_EXCEL_EPOCH = _dt.date(1899, 12, 30)


_EXACT_HEADERS = {
    "asin": "asin",
    "领星sku": "sku",
    "msku": "msku",
    "fba库存": "fba_stock",
    "fba预留库存": "fba_reserved",
    "在途库存": "fba_in_transit",
    "可售天数30": "days30",
    
    "30天可售天数": "days30",
    "档位": "grade",
    "毛利率": "margin",
    "采购中": "purchasing",
}

_CONTAINS_HEADERS = [(("本地", "库存"), "local_stock")]


_REQUIRED = ("asin", "days30")











ALL_BACKFILL = ("fba_stock", "fba_reserved", "fba_in_transit",
                "local_stock", "purchasing", "grade", "margin")


def parse_backfill(raw: Optional[str]) -> Tuple[str, ...]:
    """`"fba_stock,fba_reserved"` → 白名单。留空 = 全部(铺货组的行为)。

    认不得的键当场报错 —— 配错一个字就静默少回填一列,比报错难查得多。
    """
    parts = [p.strip() for p in str(raw or "").split(",") if p.strip()]
    if not parts:
        return ALL_BACKFILL
    bad = [p for p in parts if p not in ALL_BACKFILL]
    if bad:
        raise WriteError(f"backfill_cols 里有认不得的列: {bad};可选:{list(ALL_BACKFILL)}")
    return tuple(parts)


class WriteError(RuntimeError):
    """这张表不能写。消息要能直接给运营看。"""


def looks_like_asin(text: Any) -> bool:
    """See the collaboration README for environment and data scope."""
    raw = str(text or "").strip()
    return len(raw) == 10 and raw.isalnum()


@dataclass
class SheetLayout:
    columns: Dict[str, int]
    last_data_row: int
    asin_rows: Dict[str, int]
    msku_rows: Dict[str, int]
    sku_rows: Dict[str, int]
    skus: List[str]
    
    date_cols: List[Tuple[int, _dt.date]] = field(default_factory=list)
    
    first_data_row: int = FIRST_DATA_ROW
    
    formula_cells: Set[Tuple[int, int]] = field(default_factory=set)
    
    zero_asin_rows: Set[int] = field(default_factory=set)


def excel_serial(day: _dt.date) -> int:
    return (day - _EXCEL_EPOCH).days


def header_date(cell: Any) -> Optional[_dt.date]:
    """See the collaboration README for environment and data scope."""
    if isinstance(cell, _dt.datetime):
        return cell.date()
    if isinstance(cell, _dt.date):
        return cell
    if isinstance(cell, bool):
        return None
    if isinstance(cell, (int, float)) and 40000 < cell < 60000:
        return _EXCEL_EPOCH + _dt.timedelta(days=int(cell))
    return None


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _formula_asins(path: Path, sheet_name: str, columns: Sequence[int]) -> Dict[int, Set[str]]:
    """流式读取 ASIN 公式的有效编号及 0 占位结果，不重开整本 openpyxl。"""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    letters = {num_to_col(col) for col in columns}
    found: Dict[int, Set[str]] = {}
    with ZipFile(path) as zf, zf.open(sheet_part_name(zf, sheet_name)) as stream:
        in_cell = False
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                if element.tag == ns + "c":
                    in_cell = True
                continue
            if element.tag == ns + "c":
                ref = element.get("r", "")
                col = ref.rstrip("0123456789")
                if (col in letters and element.find(ns + "f") is not None
                        and element.get("t") in (None, "str", "n")):
                    value = (element.findtext(ns + "v") or "").strip()
                    if looks_like_asin(value) or value in ("0", "0.0"):
                        found.setdefault(int(ref[len(col):]), set()).add(value)
                in_cell = False
            if not in_cell:
                element.clear()
    return found


def read_layout(path: Path, sheet_name: str = SHEET_NAME) -> SheetLayout:
    try:
        return _scan_layout(path, sheet_name)
    except ValueError:
        
        if not _needs_ref_normalization(_read_sheet_xml(path, sheet_name)):
            raise
        normalized = _normalized_copy(path, sheet_name)
        try:
            return _scan_layout(normalized, sheet_name)
        finally:
            normalized.unlink(missing_ok=True)


def _scan_layout(path: Path, sheet_name: str = SHEET_NAME) -> SheetLayout:
    """一次流式扫描拿齐:表头列号、最后一行、ASIN/MSKU/SKU 各自的行号。

    影刀是「每写一个值就在列里 Find 一次行号」—— 一个店铺几百次 Find。这里一次扫完,
    结果一样,但 100MB 的表只读一遍。
    """
    wb = load_value_workbook(path, sheet_name)
    try:
        if sheet_name not in wb.sheetnames:
            raise WriteError(
                f"这个工作簿里没有「{sheet_name}」工作表(有的是:{'、'.join(wb.sheetnames[:6])})"
            )
        ws = wb[sheet_name]

        columns: Dict[str, int] = {}
        asin_columns: List[int] = []
        formula_asins: Optional[Dict[int, Set[str]]] = None
        asin_rows: Dict[str, int] = {}
        msku_rows: Dict[str, int] = {}
        sku_rows: Dict[str, int] = {}
        skus: List[str] = []
        last_data_row = HEADER_ROW
        first_data_row: Optional[int] = None
        date_cols: List[Tuple[int, _dt.date]] = []
        formula_cells: Set[Tuple[int, int]] = set()
        zero_asin_rows: Set[int] = set()
        backfill_cols: List[int] = []

        for row_no, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if row_no == HEADER_ROW:
                for idx, cell in enumerate(row, start=1):
                    text = _norm(cell)
                    if not text:
                        continue
                    key = _EXACT_HEADERS.get(text)
                    if key is None:
                        for parts, candidate in _CONTAINS_HEADERS:
                            if all(p in text for p in parts):
                                key = candidate
                                break
                    
                    if key == "asin":
                        asin_columns.append(idx)
                    
                    if key and key not in columns:
                        columns[key] = idx
                    day = header_date(cell)
                    if day is not None:
                        date_cols.append((idx, day))
                missing = [k for k in _REQUIRED if k not in columns
                           and not (k == "days30" and date_cols)]
                if missing:
                    raise WriteError(
                        f"第 {HEADER_ROW} 行里找不到必需的表头: {missing}(表结构变了?)"
                    )
                backfill_cols = [columns[k] for k in ALL_BACKFILL if k in columns]
                continue
            if row_no < FIRST_DATA_ROW:
                continue

            def cell_at(key: str) -> Any:
                col = columns.get(key)
                return row[col - 1] if col and col - 1 < len(row) else None

            candidates = [str(row[col - 1]).strip() if row[col - 1] is not None else ""
                          for col in asin_columns if col <= len(row)]
            valid_asins = {value for value in candidates if looks_like_asin(value)}
            zero_asin = any(value in ("0", "0.0") for value in candidates)
            if not valid_asins and any(value.startswith("=") for value in candidates):
                if formula_asins is None:
                    formula_asins = _formula_asins(path, sheet_name, asin_columns)
                saved_asins = formula_asins.get(row_no, set())
                valid_asins = {value for value in saved_asins if looks_like_asin(value)}
                zero_asin = zero_asin or bool(saved_asins.intersection(("0", "0.0")))
                if not valid_asins and not zero_asin:
                    
                    
                    if all(value is None or (
                        isinstance(value, str) and
                        (not value.strip() or value.startswith("="))
                    ) for value in row):
                        continue
                    raise WriteError(f"第 {row_no} 行的 ASIN 公式没有有效计算结果，请在表中核对后重跑")
            if not valid_asins and zero_asin:
                zero_asin_rows.add(row_no)
                continue
            if len(valid_asins) > 1:
                raise WriteError(
                    f"第 {row_no} 行的多个 ASIN 列不一致: {', '.join(sorted(valid_asins))}，"
                    "请核对同一行的商品编号后重跑"
                )
            asin = next(iter(valid_asins), next((value for value in candidates if value), ""))
            if asin:
                last_data_row = row_no
                asin_rows.setdefault(asin, row_no)     
            
            
            if first_data_row is None and looks_like_asin(asin):
                first_data_row = row_no
            msku = str(cell_at("msku") or "").strip()
            if msku:
                msku_rows.setdefault(msku, row_no)
            sku = str(cell_at("sku") or "").strip()
            if sku:
                sku_rows.setdefault(sku, row_no)
                skus.append(sku)
            
            for col in backfill_cols:
                v = row[col - 1] if col - 1 < len(row) else None
                if isinstance(v, str) and v.startswith("="):
                    formula_cells.add((row_no, col))
    finally:
        wb.close()

    return SheetLayout(
        columns=columns,
        last_data_row=last_data_row,
        first_data_row=first_data_row or FIRST_DATA_ROW,
        asin_rows=asin_rows,
        msku_rows=msku_rows,
        sku_rows=sku_rows,
        skus=skus,
        date_cols=date_cols,
        formula_cells=formula_cells,
        zero_asin_rows=zero_asin_rows,
    )


def insert_position(layout: SheetLayout, stat_date: _dt.date) -> int:
    """新列该插在第几列 —— **按日期插到该在的位置**,不是一律插最前面。

    这些表的日期列是「最新在左」。跑昨天的数据时新列自然落在最左(「可售天数30」右边),
    这是日常路径;但**补旧日期**时如果还插最左边,序列就乱了,而滚动窗口公式
    (`INDIRECT("AD"&ROW()&":AJ"&ROW())` = 最左边 7 列)按**列位置**取数,
    会把补进来的旧日期当成「最近 7 天」之一 —— 算错且不报错。

    规则:插在**第一个日期 <= stat_date 的列**之前。
      · 比现有全部都新 → 落在最左,即「可售天数30」右边(日常路径)
      · 与某一列同日   → 插在它前面(重跑同一天 / 切换期对拍都靠这个)
      · 夹在中间       → 落到该在的位置,序列仍然有序
      · 比现有全部都旧 → 落在最后一个日期列的右边
    """
    if not layout.date_cols:
        return layout.columns["days30"] + 1
    for col, day in layout.date_cols:
        if day <= stat_date:
            return col
    return max(col for col, _ in layout.date_cols) + 1


def _sum_formula(col: int) -> str:
    letter = num_to_col(col)
    return f"=SUM({letter}{FIRST_DATA_ROW}:{letter}{SUM_LAST_ROW})"


def _margin_value(text: Any) -> Optional[float]:
    """See the collaboration README for environment and data scope."""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        value = float(raw.rstrip("%")) / 100 if raw.endswith("%") else float(raw)
    except ValueError:
        return None
    
    
    return round(value, 10)


def _keep_formula(layout: "SheetLayout", row: int, col: int) -> bool:
    """这一格原本就是公式吗?是的话回填要绕开它。

    🔴 运营在回填列里放的是**自己维护的活算法**,语义还跟领星的数不一样
      (`=SUMIFS(发货计划!…,"空派",…)` 是空派在途,不是 FBA 在途)。
      覆盖成静态数字之后不可逆,而且他们下次改子表也带不动了。
      宁可少写一格,也不写死一个看不懂的公式 —— 跳过多少条记在 stats 里,不闷声。
    """
    return (row, col) in layout.formula_cells


def build_plan(
    layout: SheetLayout,
    *,
    stat_date: _dt.date,
    sales: Dict[str, Any],
    fba: Dict[str, Sequence[Any]],
    grades: Dict[str, Sequence[Any]],
    local_stock: Optional[Dict[str, Sequence[Any]]] = None,
    zero_fill: bool = True,
    backfill: Optional[Sequence[str]] = None,
) -> Tuple[InsertColumn, Dict[str, Any]]:
    """算出要插哪一列、要写哪些格子。**纯函数,不碰文件** —— 所以能单独断言。

    `backfill` 是允许回填的列白名单(见 `ALL_BACKFILL`),None = 全部。
    """
    cols = layout.columns
    allowed = set(ALL_BACKFILL if backfill is None else backfill)
    at = insert_position(layout, stat_date)
    writes: List[CellWrite] = []
    stats: Dict[str, Any] = {"matched_sales": 0, "matched_fba": 0, "matched_grade": 0,
                             "matched_local": 0, "kept_formulas": 0, "missing_sales_asin": [],
                             "skipped_zero_asin_rows": sorted(layout.zero_asin_rows)}

    
    writes.append(CellWrite(row=HEADER_ROW, col=at, value=excel_serial(stat_date)))
    per_row: Dict[int, Any] = {}
    for asin, qty in (sales or {}).items():
        row = layout.asin_rows.get(str(asin).strip())
        if row is None:
            stats["missing_sales_asin"].append(asin)
            continue
        per_row[row] = qty
        stats["matched_sales"] += 1
    for row in range(layout.first_data_row, layout.last_data_row + 1):
        if row in layout.zero_asin_rows:
            continue
        if row in per_row:
            writes.append(CellWrite(row=row, col=at, value=per_row[row]))
        elif zero_fill:
            
            
            
            
            
            writes.append(CellWrite(row=row, col=at, value=0))
    writes.append(CellWrite(row=1, col=at, formula=_sum_formula(at)))

    
    fba_keys = ("fba_stock", "fba_reserved", "fba_in_transit")
    fba_cols = [cols.get(k) for k in fba_keys]
    
    fba_write = [c if (c and fba_keys[i] in allowed) else None
                 for i, c in enumerate(fba_cols)]
    
    
    
    need = [c for k, c in zip(fba_keys, fba_cols) if k in allowed]
    if fba and need and all(need):
        for msku, values in fba.items():
            row = layout.msku_rows.get(str(msku).strip())
            if row is None:
                continue
            stats["matched_fba"] += 1
            for col, value in zip(fba_write, values):
                if col is None:
                    continue
                if _keep_formula(layout, row, col):
                    stats["kept_formulas"] += 1
                    continue
                
                writes.append(CellWrite(row=row, col=_shifted(col, at), value=value))
        for col in fba_write:
            if col is None:
                continue
            target = _shifted(col, at)
            writes.append(CellWrite(row=1, col=target, formula=_sum_formula(target)))

    
    local_col = cols.get("local_stock") if "local_stock" in allowed else None
    purchasing_col = cols.get("purchasing") if "purchasing" in allowed else None
    if local_stock and local_col:
        for sku, values in local_stock.items():
            row = layout.sku_rows.get(str(sku).strip())
            if row is None:
                continue
            stats["matched_local"] += 1
            if _keep_formula(layout, row, local_col):
                stats["kept_formulas"] += 1
            else:
                writes.append(
                    CellWrite(row=row, col=_shifted(local_col, at), value=_num(values[0]))
                )
            if purchasing_col and len(values) > 1:
                if _keep_formula(layout, row, purchasing_col):
                    stats["kept_formulas"] += 1
                else:
                    writes.append(
                        CellWrite(row=row, col=_shifted(purchasing_col, at), value=_num(values[1]))
                    )
        writes.append(
            CellWrite(row=1, col=_shifted(local_col, at), formula=_sum_formula(_shifted(local_col, at)))
        )
        if purchasing_col:
            target = _shifted(purchasing_col, at)
            writes.append(CellWrite(row=1, col=target, formula=_sum_formula(target)))

    
    grade_col = cols.get("grade") if "grade" in allowed else None
    margin_col = cols.get("margin") if "margin" in allowed else None
    if grades and grade_col:
        for asin, values in grades.items():
            row = layout.asin_rows.get(str(asin).strip())
            if row is None:
                continue
            stats["matched_grade"] += 1
            if _keep_formula(layout, row, grade_col):
                stats["kept_formulas"] += 1
            else:
                writes.append(CellWrite(row=row, col=_shifted(grade_col, at), value=values[0]))
            if margin_col and len(values) > 1:
                margin = _margin_value(values[1])
                if margin is None:
                    pass
                elif _keep_formula(layout, row, margin_col):
                    stats["kept_formulas"] += 1
                else:
                    writes.append(CellWrite(row=row, col=_shifted(margin_col, at), value=margin))

    stats["insert_at"] = at
    stats["insert_column"] = num_to_col(at)
    stats["rows"] = layout.last_data_row
    
    
    return InsertColumn(at=at, writes=writes, first_creatable_row=layout.first_data_row), stats


def _shifted(col: int, at: int) -> int:
    return col + 1 if col >= at else col


def _num(value: Any) -> Any:
    """See the collaboration README for environment and data scope."""
    text = str(value).strip()
    try:
        return int(text)
    except (TypeError, ValueError):
        pass
    try:
        f = float(text)
    except (TypeError, ValueError):
        return value
    
    return int(f) if f.is_integer() else f


def write_sheet(
    src: Path,
    dst: Path,
    *,
    stat_date: _dt.date,
    sales: Dict[str, Any],
    fba: Dict[str, Sequence[Any]],
    grades: Dict[str, Sequence[Any]],
    local_stock: Optional[Dict[str, Sequence[Any]]] = None,
    backfill: Optional[Sequence[str]] = None,
    sheet_name: str = SHEET_NAME,
    zero_fill: bool = True,
    layout: Optional[SheetLayout] = None,
    timings_ms: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from .timing import measure

    src, dst = Path(src), Path(dst)
    if layout is None:
        with measure(timings_ms, "read_layout"):
            layout = read_layout(src, sheet_name)
    plan, stats = build_plan(
        layout, stat_date=stat_date, sales=sales, fba=fba, grades=grades,
        local_stock=local_stock, zero_fill=zero_fill, backfill=backfill,
    )
    try:
        with measure(timings_ms, "rewrite"):
            src_xml = rewrite_workbook(src, dst, sheet_name, plan)
        with measure(timings_ms, "verify"):
            stats["verify"] = verify_insert(src, dst, sheet_name, plan, src_sheet_xml=src_xml)
    except SurgeryError as surgery_error:
        
        
        
        
        
        
        try:
            if dst.exists():
                dst.unlink()
        except OSError as unlink_error:
            raise WriteError(
                f"{str(surgery_error).strip().splitlines()[0]}"
                f";另外产出文件没能删掉({unlink_error})"
            ) from surgery_error
        raise
    return stats
