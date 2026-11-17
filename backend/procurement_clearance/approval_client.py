"""Approval-only application client. No Athena/OPS identity fallback or bot worker."""
import threading
import time

import requests

from config import config

EXPECTED_APP_ID = "external_demo_identity"
APPROVAL_CODES = {"disposal": "00000000-0000-4000-8000-620e7b0ba796", "extension": "00000000-0000-4000-8000-96abaf69565d"}
_lock = threading.Lock()
_token = ""
_expiry = 0
_credentials = None


class ApprovalError(ValueError):
    def __init__(self, message, *, uncertain=False, code=None):
        super().__init__(message)
        self.uncertain = uncertain
        self.code = code


def settings():
    cfg = config.get("feishu_clearance") or {}
    if cfg.get("app_id") != EXPECTED_APP_ID or not str(cfg.get("app_secret") or "").strip():
        raise ApprovalError("采购审批应用尚未配置，请配置独立的FEISHU_CLEARANCE_APP_ID/SECRET")
    return cfg


def request(method, url, **kwargs):
    
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.request(method, url, timeout=25, **kwargs)
            body = response.json()
    except (requests.RequestException, ValueError):
        raise ApprovalError("飞书请求结果未确认，请勿重复提交", uncertain=method == "POST") from None
    code = body.get("code") if isinstance(body, dict) else None
    if response.status_code >= 500 or code is None:
        raise ApprovalError("飞书服务结果未确认，请稍后核实", uncertain=method == "POST")
    if response.status_code != 200 or code != 0:
        message = "移除订单应用缺少当前审批接口权限，请在飞书后台开通并发布" if code == 99991672 else "飞书拒绝请求，请核对审批配置、发起人可用范围或应用权限"
        raise ApprovalError(message + f"（错误码{code}）", code=code)
    return body


def token():
    global _token, _expiry, _credentials
    cfg = settings()
    credentials = (cfg["app_id"], cfg["app_secret"])
    with _lock:
        if _token and _credentials == credentials and time.monotonic() < _expiry:
            return _token
        body = request("POST", "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal", json={"app_id": credentials[0], "app_secret": credentials[1]})
        value = body.get("tenant_access_token")
        if not value:
            raise ApprovalError("审批应用认证失败")
        _token, _credentials = value, credentials
        _expiry = time.monotonic() + max(0, int(body.get("expire", 3600)) - 60)
        return value


def read(path):
    return request("GET", "https://open.feishu.cn/open-apis/approval/v4/" + path,
                   headers={"Authorization": "Bearer " + token()}).get("data") or {}


def definition(kind):
    return read("approvals/" + APPROVAL_CODES[kind])


def instance(code):
    from uuid import UUID
    return read("instances/" + str(UUID(code)))


def upload(name, content):
    data = request("POST", "https://www.feishu.cn/approval/openapi/v2/file/upload",
        headers={"Authorization": "Bearer " + token()}, data={"name": name, "type": "attachment"},
        files={"content": (name, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}).get("data") or {}
    if not data.get("code"):
        raise ApprovalError("飞书附件上传未返回文件编码，请重试")
    return data["code"]


def create(payload):
    data = request("POST", "https://open.feishu.cn/open-apis/approval/v4/instances",
        headers={"Authorization": "Bearer " + token()}, json=payload).get("data") or {}
    if not data.get("instance_code"):
        raise ApprovalError("审批创建结果待核实，请勿重复发起", uncertain=True)
    return data
