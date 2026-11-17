"""Send the authorized daily card once; uncertain attempts require reconciliation."""
from datetime import date
import hashlib
import json
import uuid

import requests
from sqlalchemy.exc import IntegrityError

from feishu.puhuo_cohort_card import build_card
from feishu.puhuo_cohort_models import PuhuoCohortDelivery

APP_ID = "external_demo_identity"
BOT_NAME = "运营总监"
CHAT_ID = "external_demo_identity"
CHAT_NAME = "亚马逊铺货项目部"
BASE_URL = "https://open.feishu.cn/open-apis"


class DeliveryError(RuntimeError):
    """Only constant, credential-free messages may cross the scheduler boundary."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _api(session, method, path, token=None, **kwargs):
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        response = session.request(method, BASE_URL + path, headers=headers, timeout=20, **kwargs)
        result = response.json()
    except (requests.RequestException, ValueError):
        raise DeliveryError("feishu_request_unconfirmed") from None
    if response.status_code != 200 or not isinstance(result, dict) or result.get("code") != 0:
        raise DeliveryError("feishu_request_rejected")
    return result


def _identify(session, settings):
    result = _api(session, "POST", "/auth/v3/tenant_access_token/internal", json=settings)
    token = result.get("tenant_access_token")
    if not isinstance(token, str) or not token:
        raise DeliveryError("feishu_token_missing")
    bot = _api(session, "GET", "/bot/v3/info", token).get("bot", {})
    if not isinstance(bot, dict) or bot.get("app_name") != BOT_NAME:
        raise DeliveryError("puhuo_bot_identity_mismatch")
    chat = _api(session, "GET", "/im/v1/chats/" + CHAT_ID, token).get("data", {})
    if (not isinstance(chat, dict) or chat.get("name") != CHAT_NAME or chat.get("chat_mode") != "group"
            or chat.get("chat_status") != "normal" or chat.get("external") is not False):
        raise DeliveryError("puhuo_group_identity_mismatch")
    return token


def _existing(db, report_date):
    return db.query(PuhuoCohortDelivery).filter_by(
        app_id=APP_ID, chat_id=CHAT_ID, report_date=report_date,
    ).one_or_none()


def _verify(db, row, session, token):
    try:
        result = _api(session, "GET", "/im/v1/messages/" + row.message_id, token,
                      params={"user_id_type": "user_id"})
        items = [item for item in result.get("data", {}).get("items", [])
                 if item.get("message_id") == row.message_id]
        if len(items) != 1:
            raise DeliveryError("puhuo_message_readback_missing")
        item = items[0]
        sender = item.get("sender", {})
        title = json.loads(row.card_json)["header"]["title"]["content"]
        content = json.loads(item.get("body", {}).get("content", "{}"))
        if (item.get("chat_id") != CHAT_ID or sender.get("id") != APP_ID
                or sender.get("sender_type") != "app" or item.get("msg_type") != "interactive"
                or item.get("deleted") is not False or content.get("title") != title):
            raise DeliveryError("puhuo_message_readback_mismatch")
    except (DeliveryError, ValueError, TypeError, KeyError, AttributeError) as exc:
        row.status = "verify_pending"
        row.last_error = str(exc) if isinstance(exc, DeliveryError) else "puhuo_message_readback_invalid"
        db.commit()
        raise DeliveryError(row.last_error) from None
    row.status = "sent"
    row.last_error = None
    
    row.readback_json = _json({"message_id": row.message_id, "chat_id": CHAT_ID,
                              "app_id": APP_ID, "title": title, "metadata_verified": True})
    db.commit()
    return {"status": "sent", "report_date": row.report_date.isoformat(),
            "message_id": row.message_id, "metadata_verified": True}


def send_report(db, report, config):
    """Use a dedicated Portal session; never retries a POST, including across runs."""
    settings = config.get("feishu_yyzj") or {}
    if settings.get("app_id") != APP_ID or not str(settings.get("app_secret") or "").strip():
        raise DeliveryError("puhuo_yyzj_credentials_missing_or_mismatched")
    try:
        report_date = date.fromisoformat(report["as_of"])
        valid_dates = report["as_of"] == report["daily"]["date"] == report["ranking_end"]
    except (KeyError, TypeError, ValueError):
        raise DeliveryError("puhuo_report_dates_invalid") from None
    if not valid_dates or report.get("ranking_metric") != "profit_month":
        raise DeliveryError("puhuo_report_scope_mismatch")
    row = _existing(db, report_date)
    if row is not None and not row.message_id:
        raise DeliveryError("puhuo_delivery_already_attempted_requires_review")
    with requests.Session() as session:
        token = _identify(session, {"app_id": APP_ID, "app_secret": settings["app_secret"]})
        if row is not None:
            return _verify(db, row, session, token)
        card_json = _json(build_card(report, preview=False))
        if len(card_json.encode("utf-8")) >= 30000 or "\ufffd" in card_json:
            raise DeliveryError("puhuo_card_encoding_or_size_invalid")
        row = PuhuoCohortDelivery(
            app_id=APP_ID, chat_id=CHAT_ID, report_date=report_date,
            request_uuid=str(uuid.uuid5(uuid.NAMESPACE_URL, f"puhuo-cohort:{APP_ID}:{CHAT_ID}:{report_date}")),
            card_sha256=hashlib.sha256(card_json.encode("utf-8")).hexdigest(),
            card_json=card_json, status="sending",
        )
        db.add(row)
        try:
            db.commit()  
        except IntegrityError:
            db.rollback()
            if _existing(db, report_date) is None:
                raise
            raise DeliveryError("puhuo_delivery_concurrent_attempt_requires_review") from None
        try:
            response = session.request("POST", BASE_URL + "/im/v1/messages",
                params={"receive_id_type": "chat_id"}, headers={"Authorization": "Bearer " + token},
                timeout=20, json={"receive_id": CHAT_ID, "msg_type": "interactive",
                                  "content": card_json, "uuid": row.request_uuid})
            result = response.json()
        except (requests.RequestException, ValueError):
            row.status = "unknown"
            row.last_error = "puhuo_send_unconfirmed_requires_review"
            db.commit()
            raise DeliveryError(row.last_error) from None
        code = result.get("code") if isinstance(result, dict) else None
        data = result.get("data") if isinstance(result, dict) else None
        message_id = data.get("message_id") if isinstance(data, dict) else None
        row.receipt_json = _json({"http_status": response.status_code, "code": code})
        if response.status_code != 200 or code != 0 or not isinstance(message_id, str) or not message_id:
            row.status = "rejected" if response.status_code == 200 and code not in (0, None) else "unknown"
            row.last_error = "puhuo_send_not_confirmed_requires_review"
            db.commit()
            raise DeliveryError(row.last_error)
        row.message_id = message_id
        row.status = "verify_pending"
        db.commit()  
        return _verify(db, row, session, token)
