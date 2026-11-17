"""Complete committed image deliveries using supervisor-owned quantities.

A repeat upload prepares a zero-count confirmation. Only after the image commit
does it replace unresolved confirmations, so failed uploads cannot remove holds.
Approved work and its original accounting month are never counted a second time.
"""
from __future__ import annotations

from decimal import Decimal
from contextlib import nullcontext
import logging

from sqlalchemy import text

from listing.sets_review_models import ArtworkSetsReview as Review

_recovery_cursor = 0


def _ready(db, row):
    snapshot = row.workload_snapshot or {}
    if snapshot.get("quantityOwner") == "artwork_manager":
        row.workload_snapshot = {**snapshot, "deliveryReady": True,
                                 "completionPolicy": "upload_success"}
        row.status = "completed"
        from listing.services.artwork_revised_work import record_delivery
        record_delivery(db, row)


def _prior(db, current):
    query = db.query(Review).filter(
        Review.id < current.id,
        Review.status.in_(("pending", "rejected")),
        Review.designer_name == current.designer_name,
    )
    if current.group_id is None:
        query = query.filter(Review.group_id.is_(None), Review.sku == current.sku)
    else:
        query = query.filter(Review.group_id == current.group_id)
    return query.order_by(Review.id).populate_existing().with_for_update().all()


def finalize(db, *, submission_key):
    """Move existing unresolved holds to the replacement, in one Portal commit.

    The caller can safely retry after a commit whose result was lost. A failed
    transaction leaves the old holds active and the new zero-count row pending.
    """
    current = (db.query(Review).filter(Review.submission_key == submission_key)
               .populate_existing().with_for_update().one())
    if (current.workload_snapshot or {}).get("deliveryReady") is True:
        return current
    if current.status != "pending":
        raise ValueError("图片确认已发生变化，请刷新后核对")
    previous = _prior(db, current)
    if not previous:
        _ready(db, current)
        db.flush()
        return current
    
    if any(row.accounting_sets is None for row in previous):
        raise ValueError("存在历史未分笔确认，请美工主管核对后再提交图片")
    positive = [row for row in previous if row.accounting_sets > 0]
    dates = {row.accounting_at for row in positive}
    if len(dates) > 1:
        raise ValueError("存在不同完成日期的待确认记录，请美工主管核对")
    amount = sum((row.accounting_sets for row in previous), Decimal("0"))
    if amount > current.claimed_sets:
        raise ValueError("历史待确认量超过主管套数，请美工主管核对")
    
    
    if current.accounting_sets and amount:
        raise ValueError("已有同一任务的待确认交付，请刷新后重新上传")
    for row in previous:
        row.status = "superseded"
    if amount:
        current.accounting_sets = amount
        current.accounting_at = positive[0].accounting_at
    _ready(db, current)
    db.flush()
    return current


def finalize_delivery(submission_key, request):
    import database
    with database.SessionLocal() as db:
        row = finalize(db, submission_key=submission_key)
        updated = {**request, "accounting_sets": float(row.accounting_sets or 0),
                   "accounting_at": row.accounting_at,
                   "workload_snapshot": row.workload_snapshot}
        db.commit()
        return updated


def recover_delivery(engine, submission_key, *, detail_base_url="", db=None):
    """Recover only a committed business delivery; never re-upload or adjust counts."""
    try:
        if db is None:
            import database
            context = database.SessionLocal()
        else:
            context = nullcontext(db)
        with context as session:
            row = (session.query(Review).filter(Review.submission_key == submission_key)
                   .populate_existing().with_for_update().one())
            with engine.connect() as connection:
                receipt = connection.execute(text(
                    "SELECT sku FROM listing_product_events WHERE event_type='ARTWORK_DELIVERY_COMMITTED' "
                    "AND source_key=:key"), {"key": "artwork_delivery:" + submission_key}).first()
            if receipt is None or receipt[0] != row.sku:
                return {"ok": False, "pending_delivery": True,
                        "review_submission_key": submission_key,
                        "error": "尚未查到图片保存回执，未恢复确认记录，请勿重复上传"}
            
            
            from listing.services.artwork_image_mirror import recover_committed_delivery
            mirror_result = recover_committed_delivery(engine, row.sku)
            row = finalize(session, submission_key=submission_key)
            request = dict(sku=row.sku, product_name=row.product_name or "", designer=row.designer_name or "",
                claimed_sets=float(row.claimed_sets), required_sets=float(row.required_sets) if row.required_sets is not None else None,
                image_count=row.image_count or 0, operator_user_id=row.recipient_user_id or "",
                operator_name=row.recipient_name or "", accounting_sets=float(row.accounting_sets or 0),
                accounting_at=row.accounting_at, submission_key=row.submission_key, group_id=row.group_id,
                recipient_uid=row.recipient_uid, workload_snapshot=row.workload_snapshot)
            if db is None:
                session.commit()
        
        warning = None
        if db is None:
            from listing.services.artwork_delivery_notice import notification_warning
            requester_warning = notification_warning(engine, submission_key=submission_key)
            warning = "；".join(filter(None, [warning, requester_warning])) or None
        return {"ok": True, "already_completed": True, "uploaded": request["image_count"],
                "items": [], "notification_warning": warning, **mirror_result}
    except Exception:
        logging.getLogger(__name__).exception("Artwork delivery confirmation recovery pending")
        return {"ok": False, "pending_delivery": True, "review_submission_key": submission_key,
                "error": "图片已保存，交付记录待系统恢复，请勿重复上传"}


def recover_pending_deliveries(engine, *, limit=5):
    """Bounded scheduler recovery for uploads interrupted after the business commit."""
    import database
    global _recovery_cursor
    with database.SessionLocal() as db:
        query = db.query(Review.id, Review.submission_key).filter(
            Review.status == "pending", Review.submission_key.isnot(None),
            Review.workload_snapshot["quantityOwner"].as_string() == "artwork_manager",
            Review.workload_snapshot["deliveryReady"].as_boolean().is_(False),
        )
        rows = query.filter(Review.id > _recovery_cursor).order_by(Review.id).limit(limit).all()
        if not rows and _recovery_cursor:
            rows = query.order_by(Review.id).limit(limit).all()
        
        
        _recovery_cursor = rows[-1][0] if rows else 0
    return sum(bool(recover_delivery(engine, key).get("ok")) for _, key in rows)
