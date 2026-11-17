
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from product_lifecycle.services import logistics_config as config

_EXCEL_EPOCH = date(1899, 12, 30)
_DISPIMG = re.compile(r"DISPIMG", re.I)
_PRICE = re.compile(r"(\d+(?:\.\d+)?)")


def _excel_date(v: Any) -> Optional[str]:
    if v is None or v == "":
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    try:
        n = float(v)
    except (TypeError, ValueError):
        s = str(v).strip()
        return s or None
    if 20000 < n < 60000:
        return (_EXCEL_EPOCH + timedelta(days=int(n))).isoformat()
    return str(v)


def one_line(v: Any) -> str:
    """See the collaboration README for environment and data scope."""
    s = "" if v is None else str(v)
    return " ".join(seg.strip() for seg in s.splitlines() if seg.strip())


def _tiers(raw: str) -> List[Dict[str, Any]]:
    """「42.5(21kg+)\n41.5(100kg+)」→ 阶梯档位。解析不出来就返回空,原文照留。"""
    out = []
    for line in re.split(r"[\n\r]+", str(raw or "")):
        line = line.strip()
        if not line:
            continue
        price = _PRICE.search(line)
        if not price:
            continue
        
        seg = re.search(r"[（(]\s*([^）)]*?)\s*[）)]", line)
        out.append({"price": float(price.group(1)),
                    "tier": seg.group(1) if seg else "",
                    "raw": line})
    return out


def parse_channel_sheet(path: str = None) -> List[Dict[str, Any]]:
    """解析《物流发货渠道》汇总表。"""
    from openpyxl import load_workbook
    path = path or config.CHANNEL_SHEET
    if not os.path.exists(path):
        return []
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    
    hi = None
    for i, r in enumerate(rows[:20]):
        vals = [str(c or "") for c in r]
        if any("物流商" in v for v in vals) and any(v.strip() == "渠道" for v in vals):
            hi = i
            break
    if hi is None:
        return []
    header = [str(c or "").strip() for c in rows[hi]]
    idx = {name: header.index(name) for name in header if name}

    def cell(r, name):
        j = idx.get(name)
        return r[j] if (j is not None and j < len(r)) else None

    out: List[Dict[str, Any]] = []
    carry = {"国家": "", "优先物流渠道": "", "物流商": ""}
    for r in rows[hi + 1:]:
        if not any(c not in (None, "") for c in r):
            continue
        
        
        for k in carry:
            v = cell(r, k)
            if v not in (None, ""):
                carry[k] = one_line(v)
        channel = cell(r, "渠道")
        if channel in (None, ""):
            continue
        quote_raw = cell(r, "物流报价")
        is_img = bool(quote_raw and _DISPIMG.search(str(quote_raw)))
        out.append({
            "country": carry["国家"],
            "priority_mode": carry["优先物流渠道"],
            "carrier": carry["物流商"],
            "channel": one_line(channel),
            "quote_raw": "" if is_img else (str(quote_raw or "").strip()),
            "quote_is_image": is_img,
            "tiers": [] if is_img else _tiers(quote_raw),
            "aging_text": str(cell(r, "时效") or "").strip(),
            "quote_date": _excel_date(cell(r, "报价日期")),
            "note": str(cell(r, "特别说明") or "").strip(),
            "remark": ("" if (cell(r, "备注") and _DISPIMG.search(str(cell(r, "备注"))))
                       else str(cell(r, "备注") or "").strip()),
        })
    return out


def list_quote_files(directory: str = None) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    directory = directory or config.QUOTE_DIR
    out = []
    try:
        names = os.listdir(directory)
    except OSError as ex:
        
        return [{"error": f"报价表目录不可达:{directory}({ex.strerror or ex})。"
                          f"把报价表放到 backend/product_lifecycle/data/quotes/,"
                          f"或用环境变量 LGI_QUOTE_DIR 指向服务器上的副本。"}]
    for n in sorted(names):
        if not n.lower().endswith((".xlsx", ".xls", ".xlsm")):
            continue
        p = os.path.join(directory, n)
        try:
            size = os.path.getsize(p)
            mtime = date.fromtimestamp(os.path.getmtime(p)).isoformat()
        except OSError:
            size, mtime = 0, None
        out.append({"name": n, "path": p, "size_kb": round(size / 1024),
                    "modified": mtime,
                    "carrier": re.split(r"[-_ .]", n)[0]})
    return out


def sheet_index(path: str) -> List[str]:
    """列出某份货代报价表的工作表(17FEIA 有 39 个表,得能翻)。"""
    try:
        if path.lower().endswith(".xls"):
            import xlrd
            return xlrd.open_workbook(path).sheet_names()
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True)
        names = wb.sheetnames
        wb.close()
        return names
    except Exception as ex:                                    # noqa: BLE001
        return [f"(读取失败:{type(ex).__name__} {ex})"]


def read_sheet(path: str, sheet: str, max_rows: int = 200,
               max_cols: int = 25) -> Dict[str, Any]:
    """读某个工作表的原始网格,前端直接铺成表格给人看(佐证用,不做语义解析)。"""
    try:
        if path.lower().endswith(".xls"):
            import xlrd
            wb = xlrd.open_workbook(path)
            ws = wb.sheet_by_name(sheet)
            grid = [[ws.cell_value(i, j) for j in range(min(max_cols, ws.ncols))]
                    for i in range(min(max_rows, ws.nrows))]
        else:
            from openpyxl import load_workbook
            wb = load_workbook(path, data_only=True, read_only=True)
            ws = wb[sheet]
            grid = []
            for i, row in enumerate(ws.iter_rows(max_row=max_rows, max_col=max_cols,
                                                 values_only=True)):
                grid.append(["" if c is None else
                             ("[图片]" if _DISPIMG.search(str(c)) else str(c))
                             for c in row])
            wb.close()
        return {"sheet": sheet, "rows": len(grid), "grid": grid}
    except Exception as ex:                                    # noqa: BLE001
        return {"sheet": sheet, "error": f"{type(ex).__name__}: {ex}", "grid": []}
