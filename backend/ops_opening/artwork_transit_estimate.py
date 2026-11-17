"""Estimate a parcel's signing date from completed journeys at the same carrier and stage."""
from collections import defaultdict
from datetime import timedelta
import logging
from statistics import mean

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from listing.services.artwork_deadline_purchase import _time
from ops_opening.artwork_trace_source import normalized_events


_STAGES = {"pickup", "transit", "out_for_delivery"}
_SAMPLE_DAYS = 90
_MIN_SAMPLES = 3
log = logging.getLogger(__name__)


def completed_journeys(db, carriers, now):
    
    sql = text("""
        SELECT key, carrier, signed_at, CAST(result AS jsonb)->'history' AS history
        FROM ops_purchase_trace_cache
        WHERE status = 'signed' AND queried_at BETWEEN :cutoff AND :as_of
          AND carrier = ANY(:carriers) AND CAST(result AS jsonb)->>'status' = 'signed'
          AND CAST(result AS jsonb)->>'sign_verified' = 'true'
        ORDER BY queried_at DESC, key LIMIT 256
    """)
    rows = db.execute(sql, {"carriers": sorted(carriers), "as_of": now,
                            "cutoff": now - timedelta(days=_SAMPLE_DAYS)}).mappings()
    return [{"sample_id": r["key"], "carrier": r["carrier"], "signed_at": _time(r["signed_at"]),
             "stage_times": normalized_events(r["history"])} for r in rows if isinstance(r["history"], list)]


def apply_average_estimates(facts, history, now):
    now = _time(now)
    durations = defaultdict(list)
    seen = set()
    for trip in history:
        signed = trip["signed_at"]
        if not signed or not now - timedelta(days=_SAMPLE_DAYS) <= signed <= now or trip["sample_id"] in seen:
            continue
        if any(stage == "exception" for stage, _ in trip["stage_times"]):
            continue
        
        
        events = sorted(((stage, at) for stage, at in trip["stage_times"]
                         if at < signed.replace(second=0, microsecond=0)), key=lambda e: e[1])
        seen.add(trip["sample_id"])
        
        
        starts, previous = {}, None
        for stage, at in events:
            if stage in _STAGES and stage != previous:
                starts[stage] = at
            previous = stage
        for stage, at in starts.items():
            durations[trip["carrier"], stage].append((signed - at).total_seconds())
    basis = {}
    for row in facts.values():
        if row.get("trace_reason") != "in_transit" or row.get("expected_on") or row.get("received_on"):
            continue
        carrier, stage = row["trace_carrier"], row["trace_stage"]
        samples = durations[carrier, stage]
        if len(samples) < _MIN_SAMPLES:
            row["trace_reason"] = "insufficient_samples"
            continue
        seconds = mean(samples)
        row.update(inferred_expected_on=(row["trace_stage_at"] + timedelta(seconds=seconds)).date(),
                   inference_source_available=True)
        entry = basis.setdefault((carrier, stage), {
            "carrier": row.get("trace_company") or carrier,
            "stage": {"pickup": "已揽收", "transit": "运输中", "out_for_delivery": "派送中"}[stage],
            "samples": len(samples), "mean_hours": round(seconds / 3600, 1), "skus": 0})
        entry["skus"] += 1
    return [basis[key] for key in sorted(basis)]


def estimate_transit(db, facts, now):
    carriers = {r["trace_carrier"] for r in facts.values() if r.get("trace_reason") == "in_transit"}
    if not carriers:
        return []
    try:
        history = completed_journeys(db, carriers, _time(now))
    except SQLAlchemyError as exc:
        log.warning("opening transit history unavailable: %s", type(exc).__name__)
        for row in facts.values():
            if row.get("trace_reason") == "in_transit":
                row.update(trace_reason="unavailable", inference_source_available=False)
        return []
    finally:
        db.rollback()
    return apply_average_estimates(facts, history, now)
