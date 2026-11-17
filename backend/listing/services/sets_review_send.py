
"""Persist delivery snapshots; supervisor confirmation cards are retired.

Current uploads finalize from a business receipt. Legacy send entry points only
persist/reuse snapshots; they never emit confirmation cards or change decisions.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional


def resolve_supervisor_recipient(*, preferred_uid=None, db=None):
    """Resolve a live department head; missing contact data never drops a review."""
    if db is None:
        import database
        with database.SessionLocal() as session:
            return resolve_supervisor_recipient(preferred_uid=preferred_uid, db=session)
    from listing.services.artwork_manager_access import reviewer_users
    from feishu.user_map import get_feishu_uid
    users = sorted(reviewer_users(db), key=lambda user: (user.id != preferred_uid, user.id))
    empty = {"name": "", "user_id": "", "portal_user_id": None,
             "error": "未找到在职美工主管，图片已保留待主管确认"}
    first = None
    for user in users:
        recipient = {"name": user.full_name or user.username, "portal_user_id": user.id,
                     "user_id": "", "error": "美工主管未匹配飞书账号，请到工作台确认"}
        try:
            recipient["user_id"] = (get_feishu_uid(getattr(user, "phone", "") or "")
                                    or get_feishu_uid(user.username) or "")
        except Exception:
            pass
        first = first or recipient
        if recipient["user_id"]:
            recipient["error"] = None
            return recipient
    return first or empty


def notify_supervisor(db, row, *, message_suffix=""):
    """Compatibility entry: per-upload supervisor confirmation cards are retired."""
    return None


def prepare_review(*, sku: str, product_name: str, designer: str,
                   claimed_sets: float, required_sets: Optional[float],
                   image_count: int, operator_user_id: str,
                   operator_name: str = "", accounting_sets: Optional[float] = None,
                   accounting_at: Optional[datetime] = None,
                   submission_key: Optional[str] = None,
                   group_id: Optional[int] = None,
                   recipient_uid: Optional[int] = None,
                   workload_snapshot: Optional[dict] = None) -> Dict[str, Any]:
    """Commit a review before business counts; never send a notification.

    Returns plain {ok, review_id, submission_key, status}, not a detached ORM row.
    Storage/identity errors propagate: callers MUST NOT count work on failure.
    New uploads pass accounting_sets and a stable submission_key. Missing recipient
    lookup is tolerated, but retries retain that original identity snapshot.
    Cancelled/superseded preparations cannot be reused; use a new submission key.
    """
    import database
    from listing.services import sets_review as svc

    operator_user_id = (operator_user_id or "").strip()
    with database.SessionLocal() as db:
        existing = None
        if accounting_sets is not None and submission_key is not None:
            from listing.sets_review_models import ArtworkSetsReview
            existing = (db.query(ArtworkSetsReview)
                          .filter(ArtworkSetsReview.submission_key == submission_key).first())
        
        recipient_open_id = existing.recipient_open_id if existing is not None else ""
        
        

        row = svc.open_review(
            db, sku=sku, product_name=product_name, designer_name=designer,
            designer_uid=existing.designer_uid if existing is not None else None,
            claimed_sets=claimed_sets, required_sets=required_sets,
            image_count=image_count, group_id=group_id,
            accounting_sets=accounting_sets, accounting_at=accounting_at,
            submission_key=submission_key, workload_snapshot=workload_snapshot,
            recipient_open_id=recipient_open_id,
            recipient_user_id=operator_user_id, recipient_name=operator_name,
            recipient_uid=(existing.recipient_uid if existing is not None and recipient_uid is None
                           else recipient_uid))
        if row.status in ("cancelled", "superseded"):
            raise ValueError(f"submission_key belongs to a {row.status} preparation")
        result = {"ok": True, "review_id": row.id,
                  "submission_key": row.submission_key, "status": row.status}
        db.commit()
        return result


def cancel_prepared_review(submission_key: str) -> Dict[str, Any]:
    """Cancel only an unnotified pending increment; retain its immutable snapshot.

    Atomic state/message predicates protect decisions and successful notifications.
    A guarded no-op is successful with cancelled=False. Storage errors propagate.
    """
    import database
    from sqlalchemy import or_
    from listing.sets_review_models import ArtworkSetsReview as R

    if (not isinstance(submission_key, str) or not submission_key.strip()
            or len(submission_key) > 64):
        raise ValueError("submission_key must contain 1 to 64 characters")
    with database.SessionLocal() as db:
        changed = (db.query(R)
                     .filter(R.submission_key == submission_key,
                             R.accounting_sets.isnot(None), R.status == "pending",
                             or_(R.message_id.is_(None), R.message_id == ""))
                     .update({R.status: "cancelled"}, synchronize_session=False))
        db.commit()
        return {"ok": True, "cancelled": bool(changed), "submission_key": submission_key}


def send_review(*, sku: str, product_name: str, designer: str,
                claimed_sets: float, required_sets: Optional[float],
                image_count: int, operator_user_id: str,
                operator_name: str = "", detail_url: str = "",
                added_sets: Optional[float] = None,
                accounting_sets: Optional[float] = None,
                accounting_at: Optional[datetime] = None,
                submission_key: Optional[str] = None,
                group_id: Optional[int] = None,
                recipient_uid: Optional[int] = None,
                   workload_snapshot: Optional[dict] = None) -> Dict[str, Any]:
    """Legacy caller compatibility: persist the snapshot without sending a card."""
    import database
    from listing.sets_review_models import ArtworkSetsReview

    prepared = prepare_review(
        sku=sku, product_name=product_name, designer=designer,
        claimed_sets=claimed_sets, required_sets=required_sets,
        image_count=image_count, operator_user_id=operator_user_id,
        operator_name=operator_name, accounting_sets=accounting_sets,
        accounting_at=accounting_at, submission_key=submission_key, group_id=group_id,
        recipient_uid=recipient_uid,
        workload_snapshot=workload_snapshot)
    db = database.SessionLocal()
    try:
        row = db.get(ArtworkSetsReview, prepared["review_id"])
        return {"ok": True, "review_id": row.id,
                "message_id": row.message_id, "via": "disabled"}
    finally:
        try:
            db.close()
        except Exception:                                      # noqa: BLE001
            pass
