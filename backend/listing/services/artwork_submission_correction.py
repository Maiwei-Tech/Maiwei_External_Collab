"""Replace only a single pending initial submission, preserving its snapshot."""
from __future__ import annotations

from typing import Any, Callable, Optional
from uuid import uuid4

from listing.services import sets_review
from listing.sets_review_models import ArtworkSetsReview as Review


CONFLICT_MESSAGE = "已有独立改图/已确认流水，不能修改累计套数，请由负责人按本次流水核对调整"


def correct_initial_submission(
    db, *, sku: str, designer: str, sets: float, operator: str, manager: bool,
    apply_counts: Callable[[], dict[str, Any]],
    rollback_counts: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
) -> Optional[dict[str, Any]]:
    """Return None for legacy handling, or business result plus review_request.

    The zero-argument callback runs only after locked eligibility checks. Successful
    handling commits the injected session; errors roll it back without closing it.
    Independently committed counts require rollback_counts(result), which must CAS
    result['new'] back to result['old'] and return {'ok': True} on success. It runs
    after Portal rollback only for a successful, changed business write. A failed
    compensator raises an explicit manual-reconciliation error; it never succeeds
    silently. Without this callback, only shared-transaction writes are atomic.
    review_request contains send_review kwargs for delivery AFTER this commit, or
    None for an unchanged review amount or a failed business result. The legacy
    manager flag never grants anonymous approval; every replacement stays pending.
    A business changed=False retry still replaces a mismatched review.
    Returning None leaves the caller's transaction open for its legacy path.
    """
    business_result = None
    try:
        history = db.query(Review).filter(
            Review.sku == sku, Review.accounting_sets.isnot(None))
        
        
        history.order_by(Review.id).populate_existing().with_for_update().all()
        rows = (history.filter(Review.status.notin_(("cancelled", "superseded")))
                .order_by(Review.id).populate_existing().with_for_update().all())
        if not rows:
            return None
        original = rows[0]
        if (len(rows) != 1 or original.status != "pending"
                or original.group_id is not None
                or original.accounting_sets != original.claimed_sets
                or (original.designer_name or "").strip() != (designer or "").strip()):
            raise ValueError(CONFLICT_MESSAGE)
        new_sets = sets_review._submission_sets(sets, "sets")
        business_result = dict(apply_counts())
        result = dict(business_result)
        result["review_request"] = None
        if not result.get("ok"):
            db.rollback()
            return result
        if new_sets == original.claimed_sets:
            db.commit()
            return result

        original.status = "superseded"
        replacement = Review(
            sku=original.sku, product_name=original.product_name,
            designer_name=original.designer_name, designer_uid=original.designer_uid,
            claimed_sets=new_sets, accounting_sets=new_sets,
            workload_snapshot=original.workload_snapshot,
            accounting_at=original.accounting_at, submission_key=uuid4().hex,
            required_sets=original.required_sets, image_count=original.image_count,
            group_id=original.group_id,
            recipient_open_id=original.recipient_open_id,
            recipient_user_id=original.recipient_user_id,
            recipient_name=original.recipient_name, recipient_uid=original.recipient_uid,
            status="pending",
        )
        db.add(replacement)
        db.flush()
        result["review_request"] = dict(
            sku=replacement.sku, product_name=replacement.product_name or "",
            designer=replacement.designer_name or "",
            claimed_sets=float(new_sets), accounting_sets=float(new_sets),
            workload_snapshot=replacement.workload_snapshot,
            accounting_at=replacement.accounting_at,
            submission_key=replacement.submission_key,
            required_sets=(float(replacement.required_sets)
                           if replacement.required_sets is not None else None),
            image_count=replacement.image_count or 0,
            operator_user_id=replacement.recipient_user_id or "",
            operator_name=replacement.recipient_name or "",
            group_id=replacement.group_id,
        )
        db.commit()
        return result
    except Exception:
        try:
            db.rollback()
        finally:
            if (rollback_counts is not None and business_result is not None
                    and business_result.get("ok") and business_result.get("changed")):
                try:
                    restored = rollback_counts(business_result)
                    if not isinstance(restored, dict) or not restored.get("ok"):
                        raise RuntimeError("Count compensation was refused")
                except Exception as compensation_error:
                    raise RuntimeError(
                        "Review persistence failed and count compensation failed; "
                        "manual reconciliation required") from compensation_error
        raise
