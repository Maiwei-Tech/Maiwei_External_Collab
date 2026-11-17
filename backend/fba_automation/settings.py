"""服务凭证和运行开关；所有秘密仅从环境变量读取。"""
from __future__ import annotations

import hmac
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .errors import AutomationError


def flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def queue_limit() -> int:
    try:
        return max(1, min(int(os.environ.get("FBA_AUTOMATION_QUEUE_LIMIT", "20")), 200))
    except ValueError:
        return 20


@dataclass(frozen=True)
class Client:
    id: str
    shops: tuple[str, ...]

    def permits(self, shop: str) -> bool:
        return "*" in self.shops or shop.casefold() in {s.casefold() for s in self.shops}


def clients() -> list[dict]:
    from config import config

    raw = os.environ.get("FBA_AUTOMATION_CLIENTS", "").strip()
    try:
        entries = json.loads(raw) if raw else (config.get("fba_automation") or {}).get("clients", [])
    except (ValueError, TypeError):
        raise AutomationError("CLIENT_CONFIG_INVALID", "自动服务调用方配置无效") from None
    if not isinstance(entries, list):
        raise AutomationError("CLIENT_CONFIG_INVALID", "自动服务调用方配置必须是列表")
    seen = set()
    for entry in entries:
        cid = entry.get("clientId") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", cid) or cid in seen:
            raise AutomationError("CLIENT_CONFIG_INVALID", "调用方 ID 必须唯一，且为小写英文字母、数字、下划线或短横线")
        seen.add(cid)
    return entries


def _active_clients():
    for entry in clients():
        cid, env = entry.get("clientId"), entry.get("keyEnv")
        shops = entry.get("shops")
        if not isinstance(cid, str) or not cid or not isinstance(env, str):
            continue
        if not isinstance(shops, list) or not shops or not all(isinstance(s, str) and s for s in shops):
            continue
        secret = os.environ.get(env, "")
        if secret:
            yield Client(cid, tuple(shops)), secret


def submission_client(client_id: str) -> Client:
    for principal, _ in _active_clients():
        if principal.id == client_id:
            return principal
    raise AutomationError("SHOP_FORBIDDEN", "原调用方已停用，不能重新提交自动发货")


def authenticate(key: str) -> Client:
    if not key or len(key) > 512:
        raise AutomationError("UNAUTHORIZED", "需要有效的自动服务调用凭证")
    for principal, secret in _active_clients():
        if hmac.compare_digest(key.encode(), secret.encode()):
            return principal
    raise AutomationError("UNAUTHORIZED", "自动服务调用凭证无效")


def assert_worker_enabled() -> None:
    if not flag("FBA_AUTOMATION_WORKER_ENABLED"):
        raise AutomationError("WORKER_DISABLED", "自动服务执行进程未启用")
    if flag("FBA_INBOUND_WRITE_DISABLED") or flag("FBA_INVOICE_COMMENT_DISABLED"):
        raise AutomationError("WRITES_DISABLED", "当前环境禁止真实货件或审批评论操作")
    if os.environ.get("PORTAL_PROCESS_ROLE") != "fba-automation":
        raise AutomationError("WORKER_ROLE_INVALID", "仅专用 fba-automation 进程可消费自动任务")
