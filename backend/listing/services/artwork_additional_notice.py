"""One upload notice to the additional request's creator; no historical replay.

The submit audit freezes intent in the delivery transaction. An attempt is
committed before sending; an interrupted or uncertain attempt is never resent.
No worker scans old requests, and notification state does not change approval.
"""
from hashlib import sha256
import logging
from urllib.parse import urlsplit

from listing.additional_artwork_models import ArtworkAdditionalDelivery as Delivery
from listing.services import artwork_additional as service

logger = logging.getLogger(__name__)
WARNINGS = {
    "pending": "图片已交付，运营验收通知尚未发送，请联系负责人核查。",
    "failed": "图片已交付，运营验收通知未发出，请联系负责人核查；系统不会自动重发。",
    "unknown": "图片已交付，运营验收通知结果待核实；请勿重复上传，系统不会自动重发。",
}


def _intent(row):
    for event in reversed(row.audit or []):
        if (event.get("event") == "submit" and event.get("deliveryId") == row.current_delivery_id
                and (event.get("operationsNotice") or {}).get("recipientUid") == row.creator_uid):
            return event
    return None


def status(row):
    """Expose only the current delivery's notice; old deliveries have no intent."""
    intent = _intent(row)
    if intent is None:
        return None
    state = "pending"
    for event in reversed(row.audit or []):
        if event.get("deliveryId") != row.current_delivery_id:
            continue
        if event.get("event") == "operations_notice_result":
            state = event.get("status") if event.get("status") in {"sent", "failed"} else "unknown"
            break
        if event.get("event") == "operations_notice_attempt":
            state = "unknown"
            break
    return {"status": state, "deliveryId": row.current_delivery_id, "warning": WARNINGS.get(state)}


def _record(db, row, event, **fields):
    
    
    row.audit = list(row.audit or []) + [{"event": event, "at": service._now().isoformat(), **fields}]
    db.commit()


def _card(snapshot, base):
    parts = urlsplit(base)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
            or parts.password or parts.query or parts.fragment):
        raise ValueError("缺少有效门户地址")
    skus = snapshot["skus"]
    sku_text = "、".join(skus[:8])
    if len(skus) > 8:
        sku_text += f" …（共 {len(skus)} 款）"
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": "追加作图已交付，请验收图片"}},
        "elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content":
                f"追加需求 #{snapshot['requestId']}\nSKU：{sku_text}\n"
                f"美工：{snapshot['designer']}\n本次交付：{snapshot['imageCount']} 张\n"
                f"交付时间（北京时间）：{snapshot['completedAt']}"}},
            {"tag": "note", "elements": [{"tag": "plain_text", "content":
                "请在运营工作台查看本次全部图片并通过或退回；图片通过后，由美工主管核定绩效套数。"}]},
            {"tag": "action", "actions": [{"tag": "button", "type": "primary",
                "text": {"tag": "plain_text", "content": "查看并验收追加图片"},
                "url": f"{base.rstrip('/')}/listing-app/products.html?artworkAdditionalId={snapshot['requestId']}"}]},
        ],
    }


def notify_after_upload(db, *, request_id, delivery_id):
    """Called only after a new complete upload commits, not on ready replays."""
    from config import config
    from listing.services.artwork_requester import _resolve_user
    from listing.services.bulk_build.notify import _send_ops_card

    try:
        row = service.get(db, request_id, for_update=True)
        notice = status(row)
        if (row.current_delivery_id != delivery_id or row.status != "review"
                or service.operations_approval(row) or notice is None or notice["status"] != "pending"):
            db.rollback()
            return
        delivery = db.query(Delivery).filter(Delivery.id == delivery_id, Delivery.request_id == request_id).one()
        intent = _intent(row)
        if (delivery.status != "ready" or not delivery.completed_at or not delivery.image_urls
                or len(delivery.image_urls) != len(delivery.fingerprints)
                or not all(isinstance(url, str) and url.strip() for url in delivery.image_urls)
                or delivery.upload_key != intent.get("uploadKey")):
            db.rollback()
            return
        identity = {"portal_user_id": row.creator_uid, "name": row.creator_name}
        key = sha256(f"additional_artwork_notice:{request_id}:{delivery_id}:{row.creator_uid}".encode()).hexdigest()[:40]
        snapshot = {"requestId": request_id, "skus": list(row.member_skus), "designer": delivery.uploader_name,
                    "imageCount": len(delivery.image_urls), "completedAt": delivery.completed_at.strftime("%Y-%m-%d %H:%M")}
        _record(db, row, "operations_notice_attempt", deliveryId=delivery_id,
                recipientUid=identity["portal_user_id"], messageKey=key)
        outcome, message_id = "failed", None
        try:
            recipient = _resolve_user(identity)
            if not recipient.get("user_id") or recipient.get("portal_user_id") != identity["portal_user_id"]:
                raise ValueError("提交人缺少有效飞书账号")
            base = str((config.get("app") or {}).get("portal_base_url") or "").strip()
            card = _card(snapshot, base)
            outcome = "unknown"  
            message_id = _send_ops_card(recipient["user_id"], card, key)
            if not isinstance(message_id, str) or not message_id.strip():
                raise ValueError("通知未返回消息编号")
            outcome = "sent"
        except Exception as exc:
            logger.warning("Additional artwork notice incomplete: request=%s delivery=%s error=%s",
                           request_id, delivery_id, type(exc).__name__)
        row = service.get(db, request_id, for_update=True)
        _record(db, row, "operations_notice_result", deliveryId=delivery_id,
                status=outcome, **({"messageId": message_id} if outcome == "sent" else {}))
    except Exception as exc:
        db.rollback()
        
        logger.warning("Additional artwork notice pending verification: request=%s delivery=%s error=%s",
                       request_id, delivery_id, type(exc).__name__)
