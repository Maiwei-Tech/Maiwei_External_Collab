"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Sequence

import requests

OPEN_BASE = "https://open.feishu.cn/open-apis"
_NO_PROXY = {"http": None, "https": None}
_TIMEOUT = 60
MAX_ROWS_PER_CALL = 5000  

_TRANSIENT_CODES = {90235, 99991400}
_MAX_ATTEMPTS = 6
_BACKOFF_SECONDS = (2, 4, 8, 16, 30)


class FeishuSheetsError(RuntimeError):
    pass


def column_letter(index: int) -> str:
    """1 → A,26 → Z,27 → AA。"""
    letters = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


class SheetsClient:
    def __init__(self, app_id: str, app_secret: str, *, http: Optional[requests.Session] = None):
        if not app_id or not app_secret:
            raise FeishuSheetsError("飞书 IT 机器人凭证未配置(FEISHU_APP_ID_IT / FEISHU_APP_SECRET_IT)")
        self._app_id = app_id
        self._app_secret = app_secret
        self._http = http or requests.Session()
        self._token = ""
        self._exp_at = 0.0
        self._lock = threading.Lock()
        self.requests_made = 0

    
    def _tenant_token(self) -> str:
        if self._token and self._exp_at - time.time() > 60:
            return self._token
        with self._lock:
            if self._token and self._exp_at - time.time() > 60:
                return self._token
            body = self._request(
                "POST",
                "/auth/v3/tenant_access_token/internal",
                json={"app_id": self._app_id, "app_secret": self._app_secret},
                auth=False,
            )
            self._token = body["tenant_access_token"]
            self._exp_at = time.time() + int(body.get("expire", 7200)) - 300
            return self._token

    def _request(self, method: str, path: str, *, json: Any = None, auth: bool = True) -> Dict[str, Any]:
        """一次飞书调用。网络错误 / 5xx / 429 / 瞬时业务码按 2,4,8,16,30 秒退避重试,其它错误直接抛。"""
        last_error = ""
        for attempt in range(_MAX_ATTEMPTS):
            if attempt:
                self._sleep(_BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)])
            headers = {"Authorization": f"Bearer {self._tenant_token()}"} if auth else {}
            try:
                res = self._http.request(
                    method, OPEN_BASE + path, headers=headers, json=json, timeout=_TIMEOUT, proxies=_NO_PROXY
                )
            except requests.RequestException as error:
                last_error = f"网络错误:{error}"
                continue
            self.requests_made += 1
            if res.status_code == 429 or res.status_code >= 500:
                last_error = f"HTTP {res.status_code}"
                continue
            try:
                body = res.json()
            except ValueError:
                raise FeishuSheetsError(f"飞书接口 {method} {path} 返回的不是 JSON(HTTP {res.status_code})") from None
            code = body.get("code")
            if code == 0:
                return body
            if code in _TRANSIENT_CODES:
                last_error = f"{code}:{body.get('msg')}"
                continue
            raise FeishuSheetsError(f"飞书接口 {method} {path} 返回 {code}:{body.get('msg')}")
        raise FeishuSheetsError(f"飞书接口 {method} {path} 重试 {_MAX_ATTEMPTS} 次仍失败:{last_error}")

    @staticmethod
    def _sleep(seconds: float) -> None:
        time.sleep(seconds)

    
    def read_row(self, spreadsheet_token: str, sheet_id: str, row: int, width: int) -> List[str]:
        """读第 row 行前 width 列,空格子回空串(给表头核对用)。"""
        rng = f"{sheet_id}!A{row}:{column_letter(width)}{row}"
        body = self._request("GET", f"/sheets/v2/spreadsheets/{spreadsheet_token}/values/{rng}")
        values = ((body.get("data") or {}).get("valueRange") or {}).get("values") or [[]]
        cells = list(values[0]) if values else []
        cells += [""] * (width - len(cells))
        return ["" if cell is None else str(cell) for cell in cells[:width]]

    def row_count(self, spreadsheet_token: str, sheet_id: str) -> int:
        body = self._request("GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query")
        for sheet in (body.get("data") or {}).get("sheets") or []:
            if sheet.get("sheet_id") == sheet_id:
                return int((sheet.get("grid_properties") or {}).get("row_count") or 0)
        raise FeishuSheetsError(f"表格里没有 sheet_id={sheet_id} 的工作表")

    def add_rows(self, spreadsheet_token: str, sheet_id: str, count: int) -> None:
        while count > 0:
            step = min(count, MAX_ROWS_PER_CALL)
            self._request(
                "POST",
                f"/sheets/v2/spreadsheets/{spreadsheet_token}/dimension_range",
                json={"dimension": {"sheetId": sheet_id, "majorDimension": "ROWS", "length": step}},
            )
            count -= step

    def delete_rows(self, spreadsheet_token: str, sheet_id: str, start_row: int, end_row: int) -> None:
        """删第 start_row..end_row 行(1 起,含两端)。从尾部往前分段删,前面的索引不会漂。"""
        while end_row >= start_row:
            first = max(start_row, end_row - MAX_ROWS_PER_CALL + 1)
            self._request(
                "DELETE",
                f"/sheets/v2/spreadsheets/{spreadsheet_token}/dimension_range",
                json={
                    "dimension": {
                        "sheetId": sheet_id,
                        "majorDimension": "ROWS",
                        "startIndex": first,
                        "endIndex": end_row,
                    }
                },
            )
            end_row = first - 1

    def write_rows(
        self, spreadsheet_token: str, sheet_id: str, start_row: int, values: Sequence[Sequence[Any]]
    ) -> None:
        """See the collaboration README for environment and data scope."""
        width = max((len(row) for row in values), default=0)
        if not width:
            return
        last_col = column_letter(width)
        for offset in range(0, len(values), MAX_ROWS_PER_CALL):
            chunk = values[offset: offset + MAX_ROWS_PER_CALL]
            first = start_row + offset
            self._request(
                "PUT",
                f"/sheets/v2/spreadsheets/{spreadsheet_token}/values",
                json={
                    "valueRange": {
                        "range": f"{sheet_id}!A{first}:{last_col}{first + len(chunk) - 1}",
                        "values": [list(row) + [""] * (width - len(row)) for row in chunk],
                    }
                },
            )

    def set_formatter(self, spreadsheet_token: str, sheet_id: str, a1_range: str, formatter: str) -> None:
        self._request(
            "PUT",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/style",
            json={"appendStyle": {"range": f"{sheet_id}!{a1_range}", "style": {"formatter": formatter}}},
        )
