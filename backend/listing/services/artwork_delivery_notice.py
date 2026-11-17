"""Read-only upload notices to frozen demand submitters, separate from approval."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging

from sqlalchemy import bindparam, text

from listing.services import artwork_requester

logger = logging.getLogger(__name__)


def snapshot_requesters(engine, *, sku, source_json, group=None, uploaded_at, submission_key):
    """Freeze authenticated requesters before upload commit, never infer owners."""
    skus = list(dict.fromkeys((group or {}).get("skus") or [sku]))
    sources = {sku: source_json}
    recipients, missing = {}, []
    upload = {"uploadedAt": uploaded_at.isoformat(), "deliverySubmissionKey": submission_key}
    if group:
        try:
            with engine.connect() as conn:
                sources = dict(conn.execute(text(
                    "SELECT sku, source_json FROM listing_artwork_tasks WHERE sku IN :skus"
                ).bindparams(bindparam("skus", expanding=True)), {"skus": skus}).all())
        except Exception:
            return {"recipients": [], "missingSkus": skus, **upload}
    for member in skus:
        try:
            identity = artwork_requester._object(sources.get(member)).get("artwork_requester")
            if not isinstance(identity, dict):
                identity = artwork_requester._legacy_requester(engine, member, (group or {}).get("id"))
            uid = (identity or {}).get("portal_user_id")
            if not str(uid or "").isdigit() or int(uid) <= 0:
                missing.append(member)
                continue
            recipient = recipients.setdefault(int(uid), {
                "portal_user_id": int(uid), "name": str(identity.get("name") or ""), "skus": []})
            recipient["skus"].append(member)
        except Exception:
            missing.append(member)
    return {"recipients": list(recipients.values()), "missingSkus": missing, **upload}


def notify_requesters(engine, *, submission_key):
    """Notify only committed deliveries; receipt and OPS uuid prevent retry spam.

    A notification error is independent of image storage and supervisor approval.
    Old reviews without a frozen notice are deliberately not bulk-notified.
    """
    import database
    from config import config
    from listing.sets_review_models import ArtworkSetsReview as Review
    from listing.services.artwork_assign import _build_product_detail_url
    from listing.services.artwork_delivery_notice_card import delivery_notice_card
    from listing.services.bulk_build.notify import _send_ops_card

    with database.SessionLocal() as db:
        row = (db.query(Review).filter(Review.submission_key == submission_key)
               .populate_existing().with_for_update().one())
        snapshot = row.workload_snapshot or {}
        notice = snapshot.get("deliveryNotice")
        if not notice or row.status in ("cancelled", "superseded", "expired"):
            return {"ok": True, "skipped": True}
        if snapshot.get("deliveryReady") is not True:
            return {"ok": False, "warning": "图片尚未保存完成，未通知提交人"}
        
        delivery_key = notice.get("deliverySubmissionKey") or submission_key
        with engine.connect() as conn:
            committed = conn.execute(text(
                "SELECT sku FROM listing_product_events WHERE event_type='ARTWORK_DELIVERY_COMMITTED' "
                "AND source_key=:key"), {"key": "artwork_delivery:" + delivery_key}).scalar()
        if committed != row.sku:
            return {"ok": False, "warning": "图片保存回执待核实，未通知提交人"}

        failed = list(notice.get("missingSkus") or [])
        sent = 0
        for identity in notice.get("recipients") or []:
            key = f"artwork_notice:{delivery_key}:{identity['portal_user_id']}"
            with engine.connect() as conn:
                delivered = conn.execute(text(
                    "SELECT id FROM listing_product_events WHERE event_type='ARTWORK_DELIVERY_NOTIFIED' "
                    "AND source_key=:key"), {"key": key}).first()
            if delivered:
                continue
            try:
                recipient = artwork_requester._resolve_user(identity)
                if not recipient.get("user_id"):
                    raise ValueError("提交人缺少有效飞书账号")
                base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
                if not base.startswith(("https://", "http://")):
                    raise ValueError("缺少门户地址")
                
                
                skus = identity["skus"]
                card = delivery_notice_card(
                    skus=skus, product_name=(row.product_name or "") if row.sku in skus else "关联作图产品",
                    designer=row.designer_name or "", image_count=row.image_count or 0,
                    uploaded_at=datetime.fromisoformat(notice["uploadedAt"]).strftime("%Y-%m-%d %H:%M"),
                    detail_url=_build_product_detail_url(base, skus[0]),
                )
                message_id = _send_ops_card(recipient["user_id"], card, sha256(key.encode()).hexdigest()[:40])
                if not message_id:
                    raise RuntimeError("提交人通知未返回消息编号")
                with engine.begin() as conn:
                    conn.execute(text(
                        "INSERT INTO listing_product_events "
                        "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
                        "VALUES (:sku,'ARTWORK_DELIVERY_NOTIFIED',:key,:actor,:title,:detail,:at)"
                    ), {"sku": row.sku, "key": key, "actor": "system",
                        "title": "图片上传信息已通知需求提交人",
                        "detail": json.dumps({"reviewId": row.id, "recipientUid": identity["portal_user_id"],
                                              "messageId": message_id, "skus": skus}, ensure_ascii=False),
                        "at": datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)})
                sent += 1
            except Exception as exc:
                failed.extend(identity["skus"])
                logger.warning("Artwork requester notice failed: review=%s error=%s", row.id, type(exc).__name__)
        return {"ok": not failed, "sent": sent,
                "warning": "部分作图需求提交人未收到图片上传通知，请联系负责人核对" if failed else None}


def notification_warning(engine, *, submission_key):
    """Keep the upload successful even if identity, transport or receipt fails."""
    try:
        return notify_requesters(engine, submission_key=submission_key).get("warning")
    except Exception as exc:
        logger.warning("Artwork requester notification pending: error=%s", type(exc).__name__)
        return "图片已保存，提交人通知未发出，请联系负责人核对"
