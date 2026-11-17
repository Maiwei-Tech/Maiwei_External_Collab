"""自动任务的稳定错误码；对外不返回底层请求异常或凭证。"""
from __future__ import annotations

from fba_inbound.errors import display_saved_fba_error


class AutomationError(RuntimeError):
    def __init__(self, code: str, message: str, *, unknown: bool = False, context: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.unknown = unknown
        self.context = context or {}


class LeaseLost(AutomationError):
    def __init__(self):
        super().__init__("LEASE_LOST", "任务占用已失效，停止执行并等待核实", unknown=True)


class AutomationLocked(RuntimeError):
    """人工入口不能修改自动任务占用的同票记录。"""


def recovery_message(message, *, can_takeover=False):
    """保留原错误原因，恢复指引与当前接管资格一致。"""
    original = "请重新点击“读取并预览”取得最新日期后再试。"
    guarded = "请管理员到「FBA 自动服务任务」查看原任务并核实或恢复，不要在人工入口重新规划。"
    hint = "自动任务已失败，可在本页按接管提示继续处理。" if can_takeover else guarded
    return (display_saved_fba_error(message) or "").replace(original, hint).replace(guarded, hint)
