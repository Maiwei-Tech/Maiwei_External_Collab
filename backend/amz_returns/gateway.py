"""External adapters. Secrets exist only in memory; all errors shown to users are curated."""
import json
import time
import httpx
from datetime import datetime
from sqlalchemy import text
from .errors import TaskError
from .lwa import LwaTokenClient
from .transport import SpApiTransport
from .reports_client import ReportsClient

REPORT_TYPE = "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA"
EU_MARKETS = "A1F83G8C2ARO7P,A1PA6795UKMFR9,A13V1IB3VIYZZH,APJ6JRA9NG5V4,A1RKKUPIHCS9HS,AMEN7PMS3EDWL,A2NODRKZP88ZB9,A1805IZSGTT6HS,A2VIGQ35RCS4UG,ARBP9OOSHTCHU"

class Gateway:
    def __init__(self, settings, http):
        self.settings, self.http = settings, http
        self.transport = SpApiTransport(http, max_attempts=1)
        self.reports = ReportsClient(self.transport, http)
        self.lwa = LwaTokenClient(settings, http, time.monotonic)

    def directory(self, shop):
        from listing.db import get_db_engine
        with get_db_engine().connect() as conn:
            shops = conn.execute(text("SELECT Merchandising AS person, marketplace_id, Store_status FROM amz_shop_list WHERE TRIM(Shop_Name)=:shop"), {"shop": shop}).mappings().all()
            auths = conn.execute(text("SELECT seller_id, marketplace_id, refresh_token FROM sp_shop_auth WHERE name=:shop AND is_active=1"), {"shop": shop}).mappings().all()
            if len(shops) != 1 or len(auths) != 1:
                raise TaskError("directory", "店铺目录或有效授权未唯一匹配，请核对后继续")
            auth, directory = dict(auths[0]), shops[0]
            if str(directory["Store_status"] or "").strip() != "正常":
                raise TaskError("directory", "店铺授权状态异常，请核对后继续")
            from .periods import MARKETS
            if str(directory["marketplace_id"]).strip() != MARKETS[shop.rsplit("-", 1)[1]][0] or auth["marketplace_id"] != str(directory["marketplace_id"]).strip() or not str(auth["refresh_token"] or "").strip() or not str(auth["seller_id"] or "").strip():
                raise TaskError("authorization", "店铺、授权与站点不一致或授权为空")
            person = str(directory["person"] or "").strip()
            users = conn.execute(text("SELECT `用户 ID` AS user_id, `账号状态` AS status FROM user_ids WHERE TRIM(`姓名`)=:person"), {"person": person}).mappings().all() if person and person != "数字化" else []
            
            user_id = str(users[0]["user_id"] or "").strip() if len(users) == 1 and str(users[0]["status"]).strip() == "正常" else ""
            return {"shop": shop, "person": person, "user_id": user_id, "seller_id": auth["seller_id"], "marketplace_id": auth["marketplace_id"]}, auth

    def common(self, auth):
        if not self.settings.sp_api_client_id or not self.settings.sp_api_client_secret.get_secret_value():
            raise TaskError("configuration", "未配置 Amazon LWA 应用凭据")
        key = auth["seller_id"] + ":" + auth["marketplace_id"]
        async def token():
            return await self.lwa.get_access_token(key, auth["refresh_token"])
        return dict(endpoint="https://sellingpartnerapi-fe.amazon.com" if auth["marketplace_id"] == "A39IBJ37TRP1C6" else "https://sellingpartnerapi-eu.amazon.com", token_provider=token, invalidate_token=lambda: self.lwa.invalidate(key))

    async def authorize(self, auth):
        
        await self.common(auth)["token_provider"]()

    async def create_report(self, auth, params):
        return await self.reports.create_report(**self.common(auth), marketplace_id=auth["marketplace_id"], report_type=REPORT_TYPE, data_start_time=datetime.fromisoformat(params["start"]), data_end_time=datetime.fromisoformat(params["end_exclusive"]))

    async def report(self, auth, report_id):
        return await self.reports.get_report(**self.common(auth), report_id=report_id)

    async def recover_report(self, auth, params):
        response = await self.transport.request("GET", **self.common(auth), path="/reports/2021-06-30/reports", operation="getReports", params={"reportTypes": REPORT_TYPE, "pageSize": 100, "createdSince": params["report_requested_at"]})
        payload = response.json()
        matches = []
        for report in payload.get("reports", []):
            try:
                matching = (datetime.fromisoformat(report["dataStartTime"].replace("Z", "+00:00")) == datetime.fromisoformat(params["start"]) and datetime.fromisoformat(report["dataEndTime"].replace("Z", "+00:00")) == datetime.fromisoformat(params["end_exclusive"]) and auth["marketplace_id"] in report.get("marketplaceIds", []))
            except (KeyError, ValueError, TypeError):
                matching = False
            if matching:
                matches.append(report["reportId"])
        if len(matches) != 1 or payload.get("nextToken"):
            raise TaskError("report_uncertain", "报表创建结果尚不能唯一确认；请核对 Amazon 报表后再继续，系统不会重复创建", retry_seconds=300)
        return matches[0]

    async def download(self, auth, document_id):
        return await self.reports.download_document(**self.common(auth), document_id=document_id, document_format="csv")

    async def markets(self, auth, order_ids, single=False):
        params = None if single else {"MarketplaceIds": auth["marketplace_id"] if auth["marketplace_id"] == "A39IBJ37TRP1C6" else EU_MARKETS, "AmazonOrderIds": ",".join(order_ids)}
        response = await self.transport.request("GET", **self.common(auth), path="/orders/v0/orders" + ("/" + order_ids[0] if single else ""), operation="getOrder" if single else "getOrders", params=params)
        body = response.json().get("payload") or {}
        orders = [body] if single else body.get("Orders", [])
        result = {x["AmazonOrderId"]: x["MarketplaceId"] for x in orders if x.get("AmazonOrderId") in order_ids and x.get("MarketplaceId")}
        if single and not result:
            raise TaskError("market_unverified", "订单销售站点未返回，数据尚不完整", retry_seconds=300)
        return result

    async def analyze(self, params, rows):
        if not self.settings.minimax_api_key.get_secret_value():
            raise TaskError("configuration", "未配置 AMZ_RETURNS_MINIMAX_API_KEY")
        response = await self.http.post(self.settings.minimax_base_url + "/chat/completions", headers={"Authorization": "Bearer " + self.settings.minimax_api_key.get_secret_value()}, json={"model": params["model"], "messages": [{"role": "system", "content": params["prompt"]}, {"role": "user", "content": json.dumps({"rows": rows}, ensure_ascii=False)}], "max_tokens": 8192, "temperature": 0.1, "reasoning_split": True}, timeout=self.settings.minimax_timeout_seconds)
        try:
            body = response.json()
        except ValueError:
            raise TaskError("model_output", "模型响应格式不正确") from None
        status = (body.get("base_resp") or {}).get("status_code", 0) if isinstance(body, dict) else -1
        if response.status_code == 429 or status in (1002, 1008):
            raise TaskError("quota", "模型限流或额度不足，稍后自动继续", retry_seconds=3600)
        if response.status_code in (401, 403) or status in (1004, 2049):
            raise TaskError("configuration", "模型凭据或使用权限无效")
        if response.status_code >= 500:
            raise TaskError("model_network", "模型服务暂时不可用", retry_seconds=120)
        if response.status_code != 200 or status:
            raise TaskError("model_output", "模型未返回有效分析结果")
        try:
            choice = body["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise ValueError("incomplete generation")
            content = choice["message"]["content"].strip()
            if content.startswith("```json") and content.endswith("```"):
                content = content[7:-3].strip()
            parsed = json.loads(content)
            return parsed
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise TaskError("model_output", "模型响应不完整，将仅重试本批未完成记录") from None

    async def translate_names(self, params, rows):
        return await self.analyze(params, rows)

    async def prepare_send(self, route, card, request_uuid):
        from config import config
        from feishu.ops_client import EXPECTED_BOT_NAME
        cfg = config.get("feishu_ops") or {}
        if not cfg.get("enabled") or cfg.get("bot_name") != EXPECTED_BOT_NAME or not cfg.get("app_id") or not cfg.get("app_secret"):
            raise TaskError("configuration", "演示人员049的智能助手 OPS 应用未正确配置")
        if not route.get("user_id"):
            raise TaskError("recipient", "收件人未唯一匹配有效账号，请先核对人员目录")
        base = "https://open.larksuite.com/open-apis" if cfg.get("domain") == "lark" else "https://open.feishu.cn/open-apis"
        response = await self.http.post(base + "/auth/v3/tenant_access_token/internal", json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]})
        body = response.json()
        if response.status_code != 200 or body.get("code") != 0 or not body.get("tenant_access_token"):
            raise TaskError("configuration", "OPS 应用鉴权失败，消息尚未发送")
        headers = {"Authorization": "Bearer " + body["tenant_access_token"]}
        response = await self.http.get(base + "/bot/v3/info", headers=headers)
        body = response.json()
        if response.status_code != 200 or body.get("code") != 0 or (body.get("bot") or {}).get("app_name") != EXPECTED_BOT_NAME:
            raise TaskError("bot_identity", "实时机器人名称与演示人员049的智能助手不一致，已阻止发送")
        from .cards import validate_returns_message
        payload = {"receive_id": route["user_id"], "msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False), "uuid": request_uuid}
        validate_returns_message(payload)
        return base, headers, payload, cfg["app_id"]

    async def send(self, prepared):
        base, headers, payload, app_id = prepared
        try:
            response = await self.http.post(base + "/im/v1/messages", headers=headers, params={"receive_id_type": "user_id"}, json=payload)
            body = response.json()
            message_id = (body.get("data") or {}).get("message_id")
            if response.status_code != 200 or body.get("code") != 0 or not isinstance(message_id, str) or not message_id:
                raise TaskError("delivery_unknown", "无法确认飞书发送结果，请人工核对，禁止自动重发")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            raise TaskError("delivery_unknown", "无法确认飞书发送结果，请人工核对，禁止自动重发") from None
        return {"message_id": message_id, "uuid": payload["uuid"], "app_id": app_id, "bot_name": "演示人员049的智能助手", "readback_verified": False}

    async def verify(self, prepared, receipt):
        """Read back the original message; never issue another POST on failure."""
        base, headers, _, _ = prepared
        try:
            response = await self.http.get(base + "/im/v1/messages/" + receipt["message_id"], headers=headers)
            body = response.json()
            return response.status_code == 200 and body.get("code") == 0 and any(
                item.get("message_id") == receipt["message_id"] and not item.get("deleted")
                for item in (body.get("data") or {}).get("items", [])
            )
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return False
