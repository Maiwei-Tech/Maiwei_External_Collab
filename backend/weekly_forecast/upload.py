"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from weekly_forecast import weeks



_HEADER_FIELD = {
    "周次": "week", "周": "week", "week": "week",
    "平台": "platform", "platform": "platform",
    "组名": "group", "组": "group", "分组": "group", "group": "group",
    
    "采购额预估": "amount", "采购金额预估": "amount", "采购额": "amount",
    "采购金额": "amount", "采购预估": "amount",
    
    "采购量预估": "purchase_qty", "采购数量预估": "purchase_qty",
    "采购量": "purchase_qty", "采购数量": "purchase_qty",
    
    "出货量预估": "ship_qty", "发货量预估": "ship_qty", "出货量": "ship_qty",
    "发货量": "ship_qty", "出货数量": "ship_qty", "发货数量": "ship_qty",
    "备注": "note", "note": "note",
}


_SKIP_GROUPS = {"合计", "共计", "小计", "总计", "汇总"}
_SKIP_PLATFORMS = {"共计", "合计", "总计"}

_RANGE_RE = re.compile(r"(\d{1,2})\s*[/／\-.]\s*(\d{1,2})")


def _norm_header(s: Any) -> str:
    return re.sub(r"[\s()（）:：*]+", "", str(s or "")).strip().lower()


def _cell_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "".join(
            (x.get("text") or "") if isinstance(x, dict) else str(x) for x in v).strip()
    if isinstance(v, dict):
        return str(v.get("text") or "").strip()
    return str(v).strip()


def _num(v: Any, *, integer: bool = False) -> Optional[float]:
    """空 → None(= 不填这个格);其余转数字。去掉千分位/货币符号。负数按 0。"""
    s = _cell_text(v)
    if not s:
        return None
    s = re.sub(r"[,,¥$€£\s]", "", s)
    s = s.rstrip("%")  
    try:
        f = float(s)
    except ValueError:
        return None
    f = max(0.0, f)
    return int(round(f)) if integer else round(f, 2)


def candidate_mondays(today: date, *, back: int = 8, forward: int = 16) -> List[date]:
    """匹配周次用的候选周一集合:今天往前 back 周、往后 forward 周。

    区间不到一年,故 (月,日) 在里面唯一,能靠日期区间反查出确切的周一 ——
    绕开「12/29 属于哪一年」这种跨年歧义,也彻底不信手打的周号。
    """
    first = weeks.week_start_of(today) - timedelta(days=7 * back)
    return [first + timedelta(days=7 * i) for i in range(back + forward + 1)]


def parse_week_label(label: Any, today: date,
                     candidates: Optional[Sequence[date]] = None) -> Optional[date]:
    """See the collaboration README for environment and data scope."""
    s = _cell_text(label)
    if not s:
        return None
    cands = list(candidates) if candidates is not None else candidate_mondays(today)

    
    iso = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if iso:
        try:
            d = date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
            return weeks.week_start_of(d)
        except ValueError:
            pass

    
    
    
    ranges = _RANGE_RE.findall(s)
    if ranges:
        start_by_mon = {(c.month, c.day): c for c in cands}
        end_by_sun = {((c + timedelta(days=6)).month, (c + timedelta(days=6)).day): c
                      for c in cands}
        mo, da = int(ranges[0][0]), int(ranges[0][1])
        if (mo, da) in start_by_mon:                 
            return start_by_mon[(mo, da)]
        if len(ranges) >= 2:                          
            emo, eda = int(ranges[1][0]), int(ranges[1][1])
            if (emo, eda) in end_by_sun:
                return end_by_sun[(emo, eda)]
    return None


def parse_rows(rows: Sequence[Sequence[Any]], *, today: date) -> Dict[str, Any]:
    """长表 rows(第一行表头)→ {items, errors, skipped, weeks, columns}。

    items 里每条 = {week_start(date), platform, group, amount, purchase_qty,
                    ship_qty, note, row}。只做解析与自检,不查库、不落库。
    """
    rows = [r for r in rows if r is not None]
    if not rows:
        return {"items": [], "errors": [{"row": 0, "why": "空表"}],
                "skipped": [], "weeks": [], "columns": {}}

    header = rows[0]
    colmap: Dict[str, int] = {}
    for i, h in enumerate(header):
        field = _HEADER_FIELD.get(_norm_header(h))
        if field and field not in colmap:
            colmap[field] = i

    missing = [c for c in ("week", "platform", "group") if c not in colmap]
    if missing:
        return {"items": [], "errors": [{
            "row": 1, "why": f"表头缺少必要列: {missing}(需要 周次/平台/组名)"}],
            "skipped": [], "weeks": [], "columns": colmap}
    if not any(c in colmap for c in ("amount", "purchase_qty", "ship_qty")):
        return {"items": [], "errors": [{
            "row": 1, "why": "表头里找不到任何预估列(采购额/采购量/出货量)"}],
            "skipped": [], "weeks": [], "columns": colmap}

    cands = candidate_mondays(today)
    items, errors, skipped = [], [], []
    week_set = set()

    def get(row, field):
        i = colmap.get(field)
        return row[i] if (i is not None and i < len(row)) else None

    for n, row in enumerate(rows[1:], start=2):
        plat = _cell_text(get(row, "platform"))
        grp = _cell_text(get(row, "group"))
        if not plat and not grp:
            continue  
        if grp in _SKIP_GROUPS or plat in _SKIP_PLATFORMS:
            skipped.append({"row": n, "platform": plat, "group": grp, "why": "小计/合计行"})
            continue
        if not plat or not grp:
            errors.append({"row": n, "why": f"平台或组名为空(平台={plat!r} 组名={grp!r})"})
            continue

        ws = parse_week_label(get(row, "week"), today, cands)
        if ws is None:
            errors.append({"row": n, "platform": plat, "group": grp,
                           "why": f"周次识别不了: {_cell_text(get(row, 'week'))!r}"})
            continue

        amount = _num(get(row, "amount")) if "amount" in colmap else None
        pqty = _num(get(row, "purchase_qty"), integer=True) if "purchase_qty" in colmap else None
        sqty = _num(get(row, "ship_qty"), integer=True) if "ship_qty" in colmap else None
        if amount is None and pqty is None and sqty is None:
            skipped.append({"row": n, "platform": plat, "group": grp, "why": "三项预估都空"})
            continue

        week_set.add(ws)
        items.append({
            "week_start": ws, "platform": plat, "group": grp,
            "amount": amount, "purchase_qty": pqty, "ship_qty": sqty,
            "note": _cell_text(get(row, "note")) or None, "row": n,
        })

    return {
        "items": items, "errors": errors, "skipped": skipped,
        "weeks": sorted(week_set), "columns": colmap,
    }


def load_rows_from_bytes(data: bytes) -> List[List[Any]]:
    """xlsx 字节 → rows(取第一个 sheet)。openpyxl data_only 拿计算后的值。"""
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return rows
