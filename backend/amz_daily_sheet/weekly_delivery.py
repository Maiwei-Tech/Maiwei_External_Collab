"""See the collaboration README for environment and data scope."""
import json
from urllib.parse import quote

import httpx
EXPECTED_BOT_NAME = "雅典娜"


class DeliveryError(RuntimeError):
    def __init__(self, message, *, retry=False, unknown=False):
        super().__init__(message)
        self.retry, self.unknown = retry, unknown


class ListingSender:
    def __init__(self, http):
        from config import config
        self.cfg = config.get("feishu") or {}
        self.base = ("https://open.larksuite.com/open-apis" if self.cfg.get("domain") == "lark"
                     else "https://open.feishu.cn/open-apis")
        self.http, self.headers = http, None

    async def identify(self):
        cfg = self.cfg
        if (not cfg.get("enabled")
                or not cfg.get("app_id") or not cfg.get("app_secret")
                or str(cfg["app_id"]).startswith("REPLACE_ME") or str(cfg["app_secret"]).startswith("REPLACE_ME")):
            raise DeliveryError("雅典娜应用未正确配置")
        try:
            response = await self.http.post(self.base + "/auth/v3/tenant_access_token/internal",
                json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]})
            body = response.json()
            if response.status_code != 200 or body.get("code") != 0 or not body.get("tenant_access_token"):
                raise DeliveryError("雅典娜应用令牌未取得", retry=True)
            headers = {"Authorization": "Bearer " + body["tenant_access_token"]}
            response = await self.http.get(self.base + "/bot/v3/info", headers=headers)
            body = response.json()
            if response.status_code != 200 or body.get("code") != 0:
                raise DeliveryError("雅典娜机器人身份未核实", retry=True)
            if (body.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
                raise DeliveryError("实际机器人不是雅典娜，停止发送")
            self.headers = headers
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            raise DeliveryError("雅典娜机器人身份暂不可核实", retry=True) from None

    async def send(self, user_id, card, request_uuid):
        if not self.headers:
            raise DeliveryError("雅典娜机器人身份尚未核实")
        payload = {"receive_id": user_id, "msg_type": "interactive",
                   "content": json.dumps(card, ensure_ascii=False, separators=(",", ":")), "uuid": request_uuid}
        if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 30000:
            raise DeliveryError("分析超过飞书单条消息容量，未发送；不会自动拆成多条")
        try:
            response = await self.http.post(self.base + "/im/v1/messages", headers=self.headers,
                params={"receive_id_type": "user_id"},
                json=payload)
            body = response.json()
            if response.status_code == 429 or (response.status_code == 200 and body.get("code") in (99991400, 99991401)):
                raise DeliveryError("飞书限流，稍后重试", retry=True)
            if response.status_code == 200 and isinstance(body.get("code"), int) and body["code"] != 0:
                raise DeliveryError("飞书明确拒绝发送，核查账号或应用权限")
            message_id = (body.get("data") or {}).get("message_id")
            if response.status_code != 200 or body.get("code") != 0 or not isinstance(message_id, str) or not message_id:
                raise DeliveryError("飞书发送结果未确认，禁止自动重发", unknown=True)
            return message_id
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            raise DeliveryError("飞书发送结果未确认，禁止自动重发", unknown=True) from None

    async def verify(self, message_id):
        try:
            response = await self.http.get(self.base + "/im/v1/messages/" + quote(message_id, safe=""), headers=self.headers)
            body = response.json()
            items = (body.get("data") or {}).get("items", [])
            return response.status_code == 200 and body.get("code") == 0 and any(
                x.get("message_id") == message_id and not x.get("deleted")
                and (x.get("sender") or {}).get("sender_type") == "app"
                and (x.get("sender") or {}).get("id") == self.cfg["app_id"] for x in items)
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return False


async def deliver(db, row, sender):
    if row.status in ("sent", "unknown", "rejected"):
        return
    if row.status == "sending":
        row.status, row.problem = "unknown", "上次发送中断，禁止自动重发"
        db.commit()
        return
    if row.status == "verify_pending" and row.message_id:
        if await sender.verify(row.message_id):
            row.status, row.problem = "sent", None
        else:
            row.problem = "已取得消息ID，回读暂未核实；不重复发送"
        db.commit()
        return
    row.status, row.problem = "sending", None
    row.attempts += 1
    db.commit()
    try:
        row.message_id = await sender.send(row.user_id, row.card, row.request_uuid)
        row.status = "verify_pending"
        db.commit()  
        if await sender.verify(row.message_id):
            row.status = "sent"
        else:
            row.problem = "已取得消息ID，回读暂未核实；不重复发送"
    except DeliveryError as exc:
        row.status = "unknown" if exc.unknown else "pending" if exc.retry else "rejected"
        row.problem = str(exc)
    db.commit()
