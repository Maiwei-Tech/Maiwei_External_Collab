"""Bounded recovery of upload notices, without changing images or approvals."""
from __future__ import annotations

import logging

from sqlalchemy import bindparam, text

from listing.sets_review_models import ArtworkSetsReview as Review

logger = logging.getLogger(__name__)
_recovery_cursor = 0
PAGE_SIZE = 100
SCAN_LIMIT = 1000


def _receipt_keys(submission_key, snapshot):
    notice = (snapshot or {}).get("deliveryNotice") or {}
    delivery_key = notice.get("deliverySubmissionKey") or submission_key
    return {f"artwork_notice:{delivery_key}:{identity['portal_user_id']}"
            for identity in notice.get("recipients") or []}


def recover_pending_notices(engine, *, limit=5):
    """See the collaboration README for environment and data scope."""
    import database
    from listing.services.artwork_delivery_notice import notify_requesters

    global _recovery_cursor
    start = _recovery_cursor
    wrapped = False
    sent = attempted = scanned = 0
    while scanned < SCAN_LIMIT and attempted < limit:
        with database.SessionLocal() as db:
            query = db.query(Review.id, Review.submission_key, Review.workload_snapshot).filter(
                Review.submission_key.isnot(None),
                Review.status.in_(("pending", "approved", "rejected", "completed")),
                Review.workload_snapshot["quantityOwner"].as_string() == "artwork_manager",
                Review.workload_snapshot["deliveryReady"].as_boolean().is_(True),
                Review.workload_snapshot["deliveryNotice"].as_string().isnot(None),
                Review.id > _recovery_cursor,
            )
            if wrapped:
                query = query.filter(Review.id <= start)
            rows = query.order_by(Review.id).limit(min(PAGE_SIZE, SCAN_LIMIT - scanned)).all()
        if not rows:
            if not wrapped and start:
                _recovery_cursor = 0
                wrapped = True
                continue
            break
        keys_by_id = {row.id: _receipt_keys(row.submission_key, row.workload_snapshot) for row in rows}
        keys = set().union(*keys_by_id.values())
        delivered = set()
        if keys:
            with engine.connect() as conn:
                delivered = set(conn.execute(text(
                    "SELECT source_key FROM listing_product_events "
                    "WHERE event_type='ARTWORK_DELIVERY_NOTIFIED' AND source_key IN :keys"
                ).bindparams(bindparam("keys", expanding=True)), {"keys": sorted(keys)}).scalars())
        for row in rows:
            scanned += 1
            _recovery_cursor = row.id
            if not keys_by_id[row.id] - delivered:
                continue
            attempted += 1
            try:
                result = notify_requesters(engine, submission_key=row.submission_key)
                sent += int(result.get("sent") or 0)
                if result.get("ok"):
                    delivered.update(keys_by_id[row.id])
            except Exception as exc:
                logger.warning("Artwork requester notice recovery failed: review=%s error=%s",
                               row.id, type(exc).__name__)
            if attempted >= limit:
                break
    return sent
