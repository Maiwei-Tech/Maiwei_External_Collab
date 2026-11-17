
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Sequence
from urllib.parse import quote

import requests

from purchase_plan_sheet.feishu_sheets import FeishuSheetsError, SheetsClient


_BATCH = 4
_MONTH_SHEET = re.compile(r"^\s*(\d{1,2})\s*月\s*$")
_PER_CALL_TIMEOUT = 15.0     


class BudgetExceeded(FeishuSheetsError):
    """整次读表超过总时限。"""


class _DeadlineSession(requests.Session):
    """每次请求的超时 = min(单次上限, 剩余总时间);总时间用完直接抛 Timeout。"""

    def __init__(self, deadline: float):
        super().__init__()
        self.deadline = deadline

    def request(self, method, url, **kwargs):                    # noqa: D401
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise requests.Timeout("读飞书表超过总时限")
        kwargs["timeout"] = min(float(kwargs.get("timeout") or _PER_CALL_TIMEOUT), _PER_CALL_TIMEOUT, left)
        return super().request(method, url, **kwargs)


class SheetReader(SheetsClient):
    """在 SheetsClient 上加只读调用 + 总时限。"""

    def __init__(self, app_id: str, app_secret: str, *, budget_seconds: float = 40.0):
        self.budget_seconds = budget_seconds
        self._deadline = time.monotonic() + budget_seconds
        super().__init__(app_id, app_secret, http=_DeadlineSession(self._deadline))

    def _sleep(self, seconds: float) -> None:
        if time.monotonic() + seconds >= self._deadline:
            raise BudgetExceeded(f"读飞书表超过 {self.budget_seconds:g} 秒没读完")
        time.sleep(seconds)

    def title(self, spreadsheet_token: str) -> str:
        body = self._request("GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}")
        return (((body.get("data") or {}).get("spreadsheet") or {}).get("title") or "").strip()

    def month_sheets(self, spreadsheet_token: str) -> List[Dict[str, Any]]:
        """标题是「N月」的工作表,按月份排好。Sheet2 这类辅助表不要。"""
        body = self._request("GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query")
        out = []
        for s in (body.get("data") or {}).get("sheets") or []:
            m = _MONTH_SHEET.match(s.get("title") or "")
            if m:
                rows = int((s.get("grid_properties") or {}).get("row_count") or 0)
                out.append({"sheet_id": s["sheet_id"], "title": s["title"].strip(),
                            "month": int(m.group(1)), "rows": rows})
        return sorted(out, key=lambda s: s["month"])

    def read_many(self, spreadsheet_token: str, ranges: Sequence[str]) -> List[List[List[Any]]]:
        """按顺序返回每个区域的二维值。飞书按请求顺序回 valueRanges。"""
        out: List[List[List[Any]]] = []
        for i in range(0, len(ranges), _BATCH):
            chunk = ranges[i:i + _BATCH]
            q = ",".join(quote(r, safe="!:") for r in chunk)
            body = self._request(
                "GET",
                f"/sheets/v2/spreadsheets/{spreadsheet_token}/values_batch_get"
                f"?ranges={q}&valueRenderOption=UnformattedValue",
            )
            vrs = (body.get("data") or {}).get("valueRanges") or []
            if len(vrs) != len(chunk):
                raise FeishuSheetsError(f"请求 {len(chunk)} 个区域,飞书只回了 {len(vrs)} 个")
            out.extend(vr.get("values") or [] for vr in vrs)
        return out


def read_month_sheets(reader: SheetReader, spreadsheet_token: str, last_col: str) -> Dict[str, Any]:
    """读一张表的全部月份工作表:{title, sheets: [{title, month, values}]}。"""
    sheets = reader.month_sheets(spreadsheet_token)
    ranges = [f"{s['sheet_id']}!A1:{last_col}{max(s['rows'], 1)}" for s in sheets]
    values = reader.read_many(spreadsheet_token, ranges) if ranges else []
    return {
        "title": reader.title(spreadsheet_token),
        "sheets": [dict(s, values=v) for s, v in zip(sheets, values)],
    }
