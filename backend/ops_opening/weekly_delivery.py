"""开品周缺口通知：只使用已核实的 OPS 应用，发送未知时禁止自动重发。"""
import json
from urllib.parse import quote

import httpx

EXPECTED_BOT_NAME = "演示人员049的智能助手"


class DeliveryError(RuntimeError):
    def __init__(self, message, *, unknown=False, retry=False):
        super().__init__(message)
        self.unknown, self.retry = unknown, retry


class OpeningSender:
    def __init__(self, http: httpx.Client):
        from config import config

        self.cfg = dict(config.get("feishu_ops") or {})
        self.base = ("https://open.larksuite.com/open-apis"
                     if str(self.cfg.get("domain") or "feishu").lower() == "lark"
                     else "https://open.feishu.cn/open-apis")
        self.http, self.headers = http, None
        self.app_id = None

    def identify(self) -> None:
        
        self.headers, self.app_id = None, None
        cfg = self.cfg
        app_id = str(cfg.get("app_id") or "").strip()
        secret = str(cfg.get("app_secret") or "").strip()
        if (cfg.get("enabled") is not True
                or str(cfg.get("bot_name") or "").strip() != EXPECTED_BOT_NAME
                or not app_id or not secret
                or app_id.startswith("REPLACE_ME") or secret.startswith("REPLACE_ME")):
            raise DeliveryError("OPS 演示人员049的智能助手未正确配置")
        try:
            response = self.http.post(self.base + "/auth/v3/tenant_access_token/internal",
                                      json={"app_id": app_id, "app_secret": secret})
            body = response.json()
            token = body.get("tenant_access_token")
            if (response.status_code != 200 or type(body.get("code")) is not int
                    or body["code"] != 0 or not isinstance(token, str) or not token.strip()):
                raise DeliveryError("OPS 应用令牌未取得", retry=True)
            headers = {"Authorization": "Bearer " + token}
            response = self.http.get(self.base + "/bot/v3/info", headers=headers)
            body = response.json()
            if (response.status_code != 200 or type(body.get("code")) is not int
                    or body["code"] != 0):
                raise DeliveryError("OPS 机器人身份未核实", retry=True)
            if (body.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
                raise DeliveryError("实际机器人不是演示人员049的智能助手，停止发送")
            self.headers, self.app_id = headers, app_id
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            raise DeliveryError("OPS 机器人身份暂不可核实", retry=True) from None

    def send(self, user_id, card, request_uuid) -> str:
        if not self.headers:
            raise DeliveryError("OPS 机器人身份尚未核实")
        if (not isinstance(user_id, str) or not user_id.strip()
                or not isinstance(request_uuid, str) or not request_uuid.strip()):
            raise DeliveryError("通知收件人或幂等标识缺失")
        try:
            content = json.dumps(card, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError):
            raise DeliveryError("通知卡片格式无效") from None
        try:
            response = self.http.post(self.base + "/im/v1/messages", headers=self.headers,
                params={"receive_id_type": "user_id"},
                json={"receive_id": user_id, "msg_type": "interactive",
                      "content": content, "uuid": request_uuid})
            if response.status_code == 429:
                raise DeliveryError("飞书限流，稍后重试", retry=True)
            body = response.json()
            code = body.get("code")
            if response.status_code == 200 and type(code) is int and code in (99991400, 99991401):
                raise DeliveryError("飞书限流，稍后重试", retry=True)
            if (200 <= response.status_code < 500 and response.status_code != 408
                    and type(code) is int and code != 0):
                raise DeliveryError("飞书明确拒绝发送，核查账号或应用权限")
            message_id = (body.get("data") or {}).get("message_id")
            if (response.status_code != 200 or type(code) is not int or code != 0
                    or not isinstance(message_id, str) or not message_id.strip()):
                raise DeliveryError("飞书发送结果未确认，禁止自动重发", unknown=True)
            return message_id
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            raise DeliveryError("飞书发送结果未确认，禁止自动重发", unknown=True) from None

    def verify(self, message_id) -> bool:
        if not self.headers or not isinstance(message_id, str) or not message_id.strip():
            return False
        try:
            response = self.http.get(self.base + "/im/v1/messages/" + quote(message_id, safe=""),
                                     headers=self.headers)
            body = response.json()
            if (response.status_code != 200 or type(body.get("code")) is not int
                    or body["code"] != 0):
                return False
            items = (body.get("data") or {}).get("items")
            return isinstance(items, list) and any(
                isinstance(item, dict) and item.get("message_id") == message_id
                and item.get("deleted") is False
                and isinstance(item.get("sender"), dict)
                and item["sender"].get("sender_type") == "app"
                and item["sender"].get("id") == self.app_id
                for item in items)
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return False
