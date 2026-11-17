
"""把 Track123 网页版导出的结果导进 logistics_track_cache。

★ 为什么需要这条路:Track123 的网页查询被**腾讯防水墙**守着
  (页面会加载 turing.captcha.qcloud.com/TJCaptcha.js,cap_union_prehandle 的
   entry_url 就是 /cn/track)。人工查没问题,程序去点会被静默拦下 ——
  验证码是红线,不绕。所以机器要么走官方 API,要么吃人工导出的结果。

★ 落的是**同一张表** logistics_track_cache,和 API 那条路共用读取口径 ——
  地图/BI 不需要关心这批数据是导出来的还是拉下来的。

支持:.xlsx / .csv / .tsv / .txt(从 Excel 或网页直接粘贴的制表符文本)
"""
from __future__ import annotations

import csv
import io
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence


_HEADER_HINTS: Dict[str, Sequence[str]] = {
    "tracking_no": ("单号", "运单号", "tracking", "trackno", "track no", "number"),
    "status":      ("状态", "status"),
    "carrier":     ("承运商", "物流商", "carrier", "courier"),
    "delivered":   ("签收时间", "签收日期", "送达时间", "delivered", "delivery time"),
    "days":        ("天数", "时长", "days", "transit"),
    "ship_from":   ("起运", "发件国", "from", "origin"),
    "ship_to":     ("目的", "收件国", "to", "destination"),
    "detail":      ("最新轨迹", "最新状态", "详情", "last event", "detail"),
}


_STATUS_MAP = {
    "签收成功": "DELIVERED", "已签收": "DELIVERED", "delivered": "DELIVERED",
    "运输途中": "IN_TRANSIT", "运输中": "IN_TRANSIT", "in transit": "IN_TRANSIT",
    "到达待取": "PICKUP", "派送途中": "OUT_FOR_DELIVERY",
    "查询不到": "NOT_FOUND", "not found": "NOT_FOUND",
    "投递失败": "FAILED", "可能异常": "EXCEPTION", "运输过久": "EXPIRED",
    "信息收到": "INFO_RECEIVED", "收到信息": "INFO_RECEIVED",
}


def _norm_status(value: Any) -> Optional[str]:
    s = str(value or "").strip()
    if not s:
        return None
    low = s.lower()
    for k, v in _STATUS_MAP.items():
        if k in s or k in low:
            return v
    return s.upper()[:40]


def _norm_time(value: Any) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    if value in (None, ""):
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    s = str(value).strip().replace("/", "-").replace("T", " ").replace("Z", "")
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ ]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if not m:
        return None
    y, mo, d, hh, mm, ss = m.groups()
    return (f"{int(y):04d}-{int(mo):02d}-{int(d):02d} "
            f"{int(hh or 0):02d}:{int(mm or 0):02d}:{int(ss or 0):02d}")


def _norm_days(value: Any) -> Optional[int]:
    """'3天' / '3 days' / 3 → 3。取不出就 None,★ 不要瞎猜成 0 ——
    0 天和「不知道」在时效统计里是两回事。"""
    if value in (None, ""):
        return None
    m = re.search(r"(\d+)", str(value))
    return int(m.group(1)) if m else None


def _looks_tracking_no(s: str) -> bool:
    s = (s or "").strip()
    return bool(re.fullmatch(r"[A-Za-z0-9\-]{8,40}", s)) and any(c.isdigit() for c in s)


def detect_columns(header: Sequence[Any]) -> Dict[str, int]:
    """表头 → {字段: 列号}。按「包含」匹配,大小写无关。"""
    cells = [str(c or "").strip().lower() for c in header]
    out: Dict[str, int] = {}
    for field, hints in _HEADER_HINTS.items():
        for i, cell in enumerate(cells):
            if not cell:
                continue
            if any(h in cell for h in hints):
                out.setdefault(field, i)
                break
    return out


def _rows_from_file(path: str) -> List[List[Any]]:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True, read_only=True)
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        wb.close()
        return rows
    with io.open(path, encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read()
    delim = "\t" if text.count("\t") >= text.count(",") else ","
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def parse_export(path: str) -> Dict[str, Any]:
    """解析导出文件 → {'shipments': [...], 'skipped': [...], 'columns': {...}}。

    ★ 认不出表头就**报错退出**,不猜列 —— 猜错列会把「天数」当成「单号」写进库,
      那种脏数据比没有更难查。
    """
    rows = _rows_from_file(path)
    header_idx, cols = None, {}
    for i, r in enumerate(rows[:15]):
        c = detect_columns(r)
        if "tracking_no" in c:
            header_idx, cols = i, c
            break
    if header_idx is None:
        raise ValueError(
            "认不出表头 —— 需要有一列表头含「单号 / 运单号 / tracking」。"
            f"文件前几行是:{rows[:3]}")

    def cell(r: Sequence[Any], key: str) -> Any:
        j = cols.get(key)
        return r[j] if (j is not None and j < len(r)) else None

    shipments: List[Dict[str, Any]] = []
    skipped: List[str] = []
    seen: set = set()
    for r in rows[header_idx + 1:]:
        if not any(x not in (None, "") for x in r):
            continue
        no = str(cell(r, "tracking_no") or "").strip()
        if not _looks_tracking_no(no):
            if no:
                skipped.append(no)
            continue
        if no in seen:            
            continue
        seen.add(no)
        shipments.append({
            "trackingNo": no,
            "carrier": (str(cell(r, "carrier") or "").strip() or None),
            "carrierCode": None,
            "status": _norm_status(cell(r, "status")),
            "shipFrom": (str(cell(r, "ship_from") or "").strip() or None),
            "shipTo": (str(cell(r, "ship_to") or "").strip() or None),
            "firstEventAt": None,
            "deliveredAt": _norm_time(cell(r, "delivered")),
            "transitDays": _norm_days(cell(r, "days")),
            
            "events": ([{"time": _norm_time(cell(r, "delivered")),
                         "timeUtc": None, "timezone": None, "location": None,
                         "detail": str(cell(r, "detail") or "").strip() or None,
                         "subStatus": None}]
                       if str(cell(r, "detail") or "").strip() else []),
        })
    return {"shipments": shipments, "skipped": skipped, "columns": cols,
            "headerRow": header_idx}


def reconcile(engine, shipments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """跟 logistics_plan.tracking_no 对账:导进来的有多少是我们的货、有多少对不上。

    ★ 对不上的必须报出来 —— 大概率是导出时贴错了批次,悄悄入库以后没人能发现。
    """
    from sqlalchemy import bindparam, text

    nos = [s["trackingNo"] for s in shipments if s.get("trackingNo")]
    if not nos:
        return {"matched": 0, "unknown": []}
    sql = text("SELECT DISTINCT tracking_no FROM logistics_plan WHERE tracking_no IN :nos") \
        .bindparams(bindparam("nos", expanding=True))
    with engine.connect() as conn:
        known = {str(r[0]).strip() for r in conn.execute(sql, {"nos": nos}).all()}
    unknown = [n for n in nos if n not in known]
    return {"matched": len(nos) - len(unknown), "unknown": unknown}
