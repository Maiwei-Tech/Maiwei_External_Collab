"""IT-机器人专用只读考勤客户端。

官方接口：/document/server-docs/attendance-v1/{user_task,user_daily_shift,
user_approval}/query；/shift/get。查询员工类型 employee_id 对应飞书 user_id。
"""

from __future__ import annotations

from datetime import date
import re
import time
from urllib.parse import quote

import requests


class AttendanceSyncError(RuntimeError):
    """只携带内部代号、HTTP 状态和受限数字业务码，禁止响应正文、令牌或个人数据。"""


def _request_operation(method: str, path: str) -> str:
    """只使用固定接口代号，不能将班次 ID 或完整 URL 写入错误码。"""
    operations = {
        ("POST", "/auth/v3/tenant_access_token/internal"): "token",
        ("GET", "/bot/v3/info"): "bot_info",
        ("POST", "/attendance/v1/user_tasks/query"): "user_tasks",
        ("POST", "/attendance/v1/user_daily_shifts/query"): "user_daily_shifts",
        ("POST", "/attendance/v1/user_approvals/query"): "user_approvals",
    }
    if method == "GET" and path.startswith("/attendance/v1/shifts/"):
        return "shift"
    return operations.get((method, path), "unknown")


def _numeric_error_code(payload) -> str | None:
    """外部 code 仅允许至多 10 位 ASCII 数字，保证错误码安全且不超过账本长度。"""
    value = payload.get("code") if isinstance(payload, dict) else None
    if type(value) is int and 0 <= value <= 9_999_999_999:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return value
    return None


class FeishuAttendanceClient:
    BASE_URL = "https://open.feishu.cn/open-apis"
    BATCH_SIZE = 50
    MAX_DAYS = 30

    def __init__(self, settings: dict, *, session=None):
        self.app_id = str(settings.get("app_id") or "").strip()
        self.app_secret = str(settings.get("app_secret") or "").strip()
        if (not self.app_id or not self.app_secret
                or self.app_id.startswith("REPLACE_ME") or self.app_secret.startswith("REPLACE_ME")):
            raise AttendanceSyncError("it_credentials_missing")
        self.session = session or requests.Session()
        self._token = None
        self._verified = False
        self._last_request = 0.0

    @classmethod
    def from_config(cls):
        from config import config
        return cls(config.get("feishu_it") or {})

    def close(self):
        self.session.close()

    def _request(self, method: str, path: str, **kwargs):
        operation = _request_operation(method, path)
        
        remaining = 0.025 - (time.monotonic() - self._last_request)
        if remaining > 0:
            time.sleep(remaining)
        self._last_request = time.monotonic()
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        try:
            response = self.session.request(
                method, self.BASE_URL + path, headers=headers, timeout=(10, 45), **kwargs
            )
        except requests.RequestException:
            raise AttendanceSyncError(f"feishu_transport_error_at_{operation}") from None
        try:
            payload = response.json()
        except (requests.RequestException, ValueError):
            payload = None
        code = _numeric_error_code(payload)
        if response.status_code != 200:
            error = f"feishu_http_{response.status_code}"
            if code is not None:
                error += f"_code_{code}"
            raise AttendanceSyncError(f"{error}_at_{operation}") from None
        if not isinstance(payload, dict) or "code" not in payload:
            raise AttendanceSyncError(f"feishu_invalid_response_at_{operation}") from None
        if type(payload["code"]) is not int or payload["code"] != 0:
            raise AttendanceSyncError(f"feishu_code_{code or 'unknown'}_at_{operation}") from None
        return payload

    def verify_identity(self):
        self._verified = False
        self._token = None
        payload = self._request("POST", "/auth/v3/tenant_access_token/internal", json={
            "app_id": self.app_id, "app_secret": self.app_secret,
        })
        token = payload.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise AttendanceSyncError("it_token_missing")
        self._token = token
        bot = self._request("GET", "/bot/v3/info").get("bot") or {}
        name = re.sub(r"\s+", "", str(bot.get("app_name") or "")).casefold()
        if name != "it-机器人":
            self._token = None
            raise AttendanceSyncError("it_bot_identity_mismatch")
        self._verified = True

    def query(self, resource: str, user_ids: list[str], start_date: date, end_date: date):
        fields = {"user_tasks": "user_task_results", "user_daily_shifts": "user_daily_shifts",
                  "user_approvals": "user_approvals"}
        if not self._verified:
            raise AttendanceSyncError("it_bot_not_verified")
        if resource not in fields or not user_ids or len(user_ids) > self.BATCH_SIZE:
            raise AttendanceSyncError("invalid_query_batch")
        if not 0 <= (end_date - start_date).days < self.MAX_DAYS:
            raise AttendanceSyncError("invalid_query_dates")
        body = {"user_ids": user_ids, "check_date_from": int(start_date.strftime("%Y%m%d")),
                "check_date_to": int(end_date.strftime("%Y%m%d"))}
        params = {"employee_type": "employee_id"}
        if resource == "user_tasks":
            params["ignore_invalid_users"] = "false"
            body["need_overtime_result"] = False
        elif resource == "user_approvals":
            body.update({"status": 2, "check_date_type": "PeriodTime"})
        data = self._request("POST", f"/attendance/v1/{resource}/query", params=params, json=body).get("data")
        if not isinstance(data, dict) or not isinstance(data.get(fields[resource]), list):
            raise AttendanceSyncError("feishu_incomplete_response")
        if data.get("invalid_user_ids") or data.get("unauthorized_user_ids") or data.get("has_more"):
            raise AttendanceSyncError("feishu_incomplete_scope")
        rows = data[fields[resource]]
        if any(not isinstance(row, dict) or row.get("user_id") not in user_ids for row in rows):
            raise AttendanceSyncError("feishu_unexpected_user")
        return rows

    def get_shift(self, shift_id: str):
        if not self._verified:
            raise AttendanceSyncError("it_bot_not_verified")
        data = self._request("GET", f"/attendance/v1/shifts/{quote(shift_id, safe='')}",
                             params={"employee_type": "employee_id"}).get("data")
        if not isinstance(data, dict) or data.get("day_type") not in (1, 2):
            raise AttendanceSyncError("feishu_shift_incomplete")
        return {"day_type": data["day_type"]}
