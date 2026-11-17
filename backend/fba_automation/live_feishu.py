"""使用现有 FBA 应用只读核实审批与评论，不以本地旧状态放行。"""
from __future__ import annotations

import time

import requests

from fba_inbound.feishu_comment import (
    OPEN_BASE, _NO_PROXY, _TIMEOUT, _check_feishu_ok, _tenant_token, bot_open_id,
)
from .errors import AutomationError


def _read(path, params):
    
    for attempt in range(3):
        try:
            response = requests.get(
                OPEN_BASE + path, headers={"Authorization": "Bearer " + _tenant_token()},
                params=params, timeout=_TIMEOUT, proxies=_NO_PROXY,
            )
            response.raise_for_status()
            body = response.json()
            _check_feishu_ok(body, "读取审批")
            return body.get("data") or {}
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise AutomationError("FEISHU_READ_FAILED", "无法读取飞书审批最新状态或评论") from None
            time.sleep(1 + attempt)


def assert_live(instance_code):
    data = _read("/approval/v4/instances/" + instance_code, {
        "user_id_type": "open_id", "user_id": bot_open_id(),
    })
    status = str(data.get("status") or "").upper()
    if status not in {"PENDING", "APPROVED"}:
        raise AutomationError("APPROVAL_NOT_ALLOWED", "飞书审批当前状态不可执行：" + (status or "未知"))
    return data


def list_comments(instance_code):
    result, page_token, seen = [], "", set()
    for _ in range(100):
        params = {"user_id_type": "open_id", "user_id": bot_open_id(), "page_size": 100}
        if page_token:
            params["page_token"] = page_token
        data = _read("/approval/v4/instances/" + instance_code + "/comments", params)
        result.extend(data.get("comments") or [])
        token = str(data.get("page_token") or "")
        if not data.get("has_more") and not token:
            return result
        if not token or token in seen:
            raise AutomationError("COMMENT_PAGE_INVALID", "审批评论分页信息不完整，无法核实")
        seen.add(token)
        page_token = token
    raise AutomationError("COMMENT_PAGE_LIMIT", "审批评论过多，核实未完成")
