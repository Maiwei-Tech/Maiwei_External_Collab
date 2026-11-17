from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from product_ops.ai_service import STATE_QUEUED, STATE_SEEN, STATE_SKIPPED
from product_ops.models import ProductOpsAiSkuState


@dataclass(frozen=True)
class ArtworkRequestIntakeResult:
    requested: int
    queued: int
    unchanged: int
    excluded: int
    queued_skus: tuple[str, ...]


def intake_artwork_request_states(
    db: Session,
    skus: Sequence[str],
    *,
    eligible_skus: Optional[set[str]] = None,
    excluded_skus: Optional[set[str]] = None,
) -> ArtworkRequestIntakeResult:
    """Update only Product Ops intake state for artwork-requested SKUs."""
    ordered_skus: list[str] = []
    seen_skus: set[str] = set()
    for sku in skus:
        if not sku or sku in seen_skus:
            continue
        seen_skus.add(sku)
        ordered_skus.append(sku)

    now = datetime.now()
    queued_skus: list[str] = []
    excluded = 0
    candidate_skus: list[str] = []

    for sku in ordered_skus:
        if eligible_skus is not None and sku not in eligible_skus:
            excluded += 1
            continue
        if excluded_skus is not None and sku in excluded_skus:
            excluded += 1
            continue
        candidate_skus.append(sku)

    existing_states = {
        state.sku: state
        for state in (
            db.query(ProductOpsAiSkuState)
            .filter(ProductOpsAiSkuState.sku.in_(candidate_skus))
            .all()
            if candidate_skus
            else []
        )
    }

    for sku in candidate_skus:
        state = existing_states.get(sku)
        if state is None:
            db.add(
                ProductOpsAiSkuState(
                    sku=sku,
                    status=STATE_QUEUED,
                    seen_at=now,
                    auto_queued_at=now,
                )
            )
            queued_skus.append(sku)
            continue
        if state.latest_set_id:
            continue
        if state.status in {STATE_SEEN, STATE_SKIPPED}:
            state.status = STATE_QUEUED
            state.auto_queued_at = now
            queued_skus.append(sku)

    if queued_skus:
        db.commit()

    queued = len(queued_skus)
    requested = len(ordered_skus)
    return ArtworkRequestIntakeResult(
        requested=requested,
        queued=queued,
        unchanged=requested - excluded - queued,
        excluded=excluded,
        queued_skus=tuple(queued_skus),
    )
