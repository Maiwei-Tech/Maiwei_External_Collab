"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import argparse
import datetime as _dt
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import load_workbook

from .writer import FIRST_DATA_ROW, HEADER_ROW, SHEET_NAME, header_date

_EXCEL_EPOCH = _dt.date(1899, 12, 30)


_BACKFILL = ("fba_stock", "fba_reserved", "fba_in_transit", "local_stock", "purchasing",
             "grade", "margin")

_VOLATILE = {"fba_stock", "fba_reserved", "fba_in_transit", "local_stock", "purchasing"}

_HEADER_KEYS = {
    "asin": "asin",
    "fba库存": "fba_stock",
    "fba预留库存": "fba_reserved",
    "在途库存": "fba_in_transit",
    "采购中": "purchasing",
    "档位": "grade",
    "毛利率": "margin",
}


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()







def _read_sheet(path: Path) -> Tuple[Dict[str, int], List[Tuple[int, _dt.date]], List[Tuple[Any, ...]]]:
    """返回 (表头列号, [(日期列号, 日期)] 从左到右, 所有行)。一次读完,不反复开文件。"""
    wb = load_workbook(path, read_only=True, data_only=False)
    try:
        ws = wb[SHEET_NAME]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    header = rows[HEADER_ROW - 1] if len(rows) >= HEADER_ROW else ()
    cols: Dict[str, int] = {}
    date_cols: List[Tuple[int, _dt.date]] = []
    for idx, cell in enumerate(header, start=1):
        text = _norm(cell)
        key = _HEADER_KEYS.get(text)
        if key is None and "本地" in text and "库存" in text:
            key = "local_stock"
        if key and key not in cols:
            cols[key] = idx
        day = header_date(cell)
        if day is not None:
            date_cols.append((idx, day))
    return cols, date_cols, rows


def _cell(row: Tuple[Any, ...], col: Optional[int]) -> Any:
    if not col or col - 1 >= len(row):
        return None
    return row[col - 1]


def _num(v: Any) -> Optional[float]:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def compare_shop(output_path: Path, source_path: Path, stat_date: _dt.date) -> Dict[str, Any]:
    """比一个店铺。返回结构化结果,不打印 —— 打印交给 CLI,这样也能写测试。"""
    result: Dict[str, Any] = {"notes": [], "sales": None, "backfill": {}}

    out_cols, out_dates, out_rows = _read_sheet(output_path)
    if len(out_dates) < 2:
        result["notes"].append("产出文件里日期列不足两列,没法对拍")
        return result

    (mine, mine_day), (theirs, theirs_day) = out_dates[0], out_dates[1]
    if mine_day != stat_date:
        result["notes"].append(f"最左边那列日期是 {mine_day} 不是 {stat_date},门户可能没跑这一天")
        return result
    if theirs_day != stat_date:
        
        result["notes"].append(
            f"第二列日期是 {theirs_day} 不是 {stat_date},影刀当天没写这张表,无从对比"
        )
        return result

    asin_col = out_cols.get("asin")
    if not asin_col:
        result["notes"].append("产出文件里找不到 asin 列")
        return result

    
    diffs: List[Dict[str, Any]] = []
    compared = 0
    for row in out_rows[FIRST_DATA_ROW - 1:]:
        asin = str(_cell(row, asin_col) or "").strip()
        if not asin:
            continue
        compared += 1
        a, b = _num(_cell(row, mine)), _num(_cell(row, theirs))
        if a != b:
            diffs.append({"asin": asin, "portal": a, "shadowbot": b})
    result["sales"] = {"compared": compared, "diffs": diffs}

    
    
    
    
    
    
    src_cols, _src_dates, src_rows = _read_sheet(source_path)
    src_asin_col = src_cols.get("asin")
    for key in _BACKFILL:
        out_col, src_col = out_cols.get(key), src_cols.get(key)
        if not out_col or not src_col:
            continue
        col_diffs: List[Dict[str, Any]] = []
        for offset, row in enumerate(out_rows[FIRST_DATA_ROW - 1:]):
            idx = FIRST_DATA_ROW - 1 + offset
            src_row = src_rows[idx] if idx < len(src_rows) else None
            asin = str(_cell(row, asin_col) or "").strip()
            if not asin or src_row is None:
                continue
            
            if str(_cell(src_row, src_asin_col) or "").strip() != asin:
                continue
            a, b = _cell(row, out_col), _cell(src_row, src_col)
            if key in ("grade",):
                if str(a or "").strip() != str(b or "").strip():
                    col_diffs.append({"asin": asin, "row": idx + 1, "portal": a, "shadowbot": b})
                continue
            fa, fb = _num(a), _num(b)
            if fa is None or fb is None:
                continue
            if abs(fa - fb) > 1e-6:
                col_diffs.append({"asin": asin, "row": idx + 1, "portal": fa,
                                  "shadowbot": fb, "delta": round(fa - fb, 4)})
        result["backfill"][key] = {"diffs": col_diffs, "volatile": key in _VOLATILE}
    return result


def run_comparison(
    *, stat_date: Optional[_dt.date] = None, shop_names: Optional[List[str]] = None
) -> Dict[str, Any]:
    import database as _db

    from .collector import yesterday
    from .models import AmzDailySheetRun

    stat_date = stat_date or yesterday()
    db = _db.SessionLocal()
    try:
        q = db.query(AmzDailySheetRun).filter(
            AmzDailySheetRun.stat_date == stat_date,
            AmzDailySheetRun.status == "ok",
        )
        if shop_names:
            q = q.filter(AmzDailySheetRun.shop_name.in_(list(shop_names)))
        runs = q.order_by(AmzDailySheetRun.shop_name.asc()).all()
        targets = [(r.shop_name, r.output_path, r.source_path) for r in runs]
    finally:
        db.close()

    shops: List[Dict[str, Any]] = []
    for shop, out, src in targets:
        item: Dict[str, Any] = {"shop": shop}
        if not out or not src or not Path(out).exists() or not Path(src).exists():
            item["notes"] = ["产出或原件找不到了"]
            shops.append(item)
            continue
        try:
            item.update(compare_shop(Path(out), Path(src), stat_date))
        except Exception as exc:  # noqa: BLE001
            item["notes"] = [f"{type(exc).__name__}: {exc}"]
        shops.append(item)
    return {"stat_date": stat_date.isoformat(), "shops": shops}


def _print_report(report: Dict[str, Any]) -> int:
    """See the collaboration README for environment and data scope."""
    print(f"对拍日期 {report['stat_date']}(门户产出 vs 影刀写的 NAS 原件)\n")
    print("%-9s %-22s %s" % ("店铺", "单量列", "回填列(实时表的差异是预期内的)"))
    print("-" * 96)

    bad_sales = 0
    no_compare = 0
    for item in report["shops"]:
        if item.get("notes"):
            no_compare += 1
            print("%-9s %s" % (item["shop"], "、".join(item["notes"])))
            continue
        sales = item["sales"]
        n = len(sales["diffs"])
        bad_sales += 1 if n else 0
        sales_text = f"{sales['compared']} 行 · " + ("✅ 全一致" if not n else f"❌ {n} 条不一致")
        parts = []
        for key, info in item["backfill"].items():
            cnt = len(info["diffs"])
            if cnt:
                parts.append(f"{key} {cnt}{'(实时)' if info['volatile'] else ''}")
        print("%-9s %-22s %s" % (item["shop"], sales_text, "、".join(parts) or "全一致"))

    print()
    for item in report["shops"]:
        diffs = (item.get("sales") or {}).get("diffs") or []
        if diffs:
            print(f"【{item['shop']}】单量不一致的前 10 条(门户 / 影刀):")
            for d in diffs[:10]:
                print(f"    {d['asin']}  {d['portal']} / {d['shadowbot']}")
        
        for key, info in (item.get("backfill") or {}).items():
            if info["volatile"] or not info["diffs"]:
                continue
            print(f"【{item['shop']}】{key} 不一致的前 5 条(门户 / 影刀):")
            for d in info["diffs"][:5]:
                print(f"    第{d.get('row', '?')}行 {d['asin']}  {d['portal']} / {d['shadowbot']}")

    total = len(report["shops"])
    print(f"\n可对拍 {total - no_compare}/{total} 个店铺;单量列有差异的 {bad_sales} 个。")
    if bad_sales == 0 and no_compare == 0:
        print("→ 这一天两边写出来的单量完全一致。连着几天都这样就可以切了。")
    return 1 if bad_sales else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="门户产出 vs 影刀原件 逐格对拍")
    parser.add_argument("--date", help="统计日期 YYYY-MM-DD,默认昨天")
    parser.add_argument("--shop", action="append", help="只比这个店铺,可重复")
    args = parser.parse_args(argv)

    import database
    from config import config
    from db_url import build_main_db_url

    database.init_db(build_main_db_url(config["database"], charset=False))
    stat_date = _dt.date.fromisoformat(args.date) if args.date else None
    return _print_report(run_comparison(stat_date=stat_date, shop_names=args.shop))


if __name__ == "__main__":
    sys.exit(main())
