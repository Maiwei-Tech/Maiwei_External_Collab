"""One recipient notification after a committed transfer; never retry a message POST."""
import json

import requests
from sqlalchemy import text

from config import config
from listing.constants import LISTING_PRODUCT_EVENTS_TABLE as EVENTS

EXPECTED_BOT_NAME = "运营总监"


def _api(session, method, base, path, token=None, **kwargs):
    response = session.request(method, base + path,
        headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=15, **kwargs)
    result = response.json()
    if response.status_code != 200 or not isinstance(result, dict) or result.get("code") != 0:
        raise ValueError("飞书接口拒绝请求")
    return result


def _record(engine, result, operator, phase, fields):
    key = f"artwork_transfer_notice:{result['operationId']}:{phase}"
    with engine.begin() as conn:
        if conn.execute(text(f"SELECT id FROM {EVENTS} WHERE source_key=:key"), {"key": key}).first():
            raise ValueError("该转派提醒已尝试发送，请核查原消息，不要重复转派")
        conn.execute(text(f"INSERT INTO {EVENTS} "
            "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
            "VALUES (:sku,'ARTWORK_REASSIGN_NOTICE',:key,:actor,:title,:detail,CURRENT_TIMESTAMP)"),
            {"sku": result["skus"][0], "key": key, "actor": operator,
             "title": "美工转派接手提醒", "detail": json.dumps(fields, ensure_ascii=False)})


def notify_reassignment(engine, result, *, operator, base_url=""):
    fields = {"notificationSent": False}
    attempted = False
    try:
        settings = config.get("feishu_ops") or {}
        app_id = str(settings.get("app_id") or "").strip()
        app_secret = str(settings.get("app_secret") or "").strip()
        if (not settings.get("enabled")
                or any(not value or value.startswith("REPLACE_ME") for value in (app_id, app_secret))):
            raise ValueError("OPS 通知应用未正确配置，转派已保存")
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT DISTINCT `用户 ID` AS uid FROM user_ids "
                "WHERE TRIM(SUBSTRING_INDEX(`姓名`, '|', 1))=:name "
                "AND `账号状态` IN ('正常','在职') AND TRIM(COALESCE(`用户 ID`,'')) <> ''"),
                {"name": result["designer"]}).mappings().all()
        if len(rows) != 1:
            raise ValueError("接手美工的飞书账号未唯一匹配，转派已保存")
        recipient = rows[0]["uid"]
        base = "https://open.larksuite.com/open-apis" if settings.get("domain") == "lark" else "https://open.feishu.cn/open-apis"
        with requests.Session() as session:
            token = _api(session, "POST", base, "/auth/v3/tenant_access_token/internal",
                json={"app_id": app_id, "app_secret": app_secret}).get("tenant_access_token")
            if not token:
                raise ValueError("无法取得 OPS 通知凭据，转派已保存")
            bot = _api(session, "GET", base, "/bot/v3/info", token).get("bot") or {}
            
            if bot.get("app_name") != EXPECTED_BOT_NAME:
                raise ValueError("通知机器人身份不符，已停止发送，转派已保存")
            card = {
                "header": {"template": "blue", "title": {"tag": "plain_text", "content": "美工作图任务已转派给你"}},
                "elements": [{"tag": "div", "text": {"tag": "plain_text", "content":
                    f"转派人：{operator}\n原美工：{result['previousDesigner']}\n接手美工：{result['designer']}\n"
                    f"SKU：{'、'.join(result['skus'])}\n转派说明：{result['reason'] or '无'}"}},
                    {"tag": "action", "actions": [{"tag": "button", "type": "primary",
                     "text": {"tag": "plain_text", "content": "打开美工工作台"},
                     "url": base_url.rstrip('/') + "/listing-app/artwork.html"}]}],
            }
            _record(engine, result, operator, "attempt", {"recipientUserId": recipient, "card": card})
            attempted = True
            sent = _api(session, "POST", base, "/im/v1/messages", token,
                params={"receive_id_type": "user_id"}, json={"receive_id": recipient,
                "msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False),
                "uuid": result["operationId"]})
            message_id = (sent.get("data") or {}).get("message_id")
            if not message_id:
                raise ValueError("飞书未返回消息编号，请核查接手提醒，勿重复转派")
            fields.update(notificationSent=True, notificationUserId=recipient, notificationMessageId=message_id)
    except ValueError as exc:
        fields["notificationWarning"] = str(exc)
    except Exception:
        fields["notificationWarning"] = "转派已保存，接手提醒结果待核查，请勿重复转派"
    if attempted:
        try:
            _record(engine, result, operator, "result", fields)
        except Exception:
            fields["notificationWarning"] = "转派已保存，提醒记录待核查，请勿重复转派"
    return fields
