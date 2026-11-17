"""Procurement and artwork progress for eligible SKUs opened this calendar week."""
from datetime import date, datetime, timedelta

from ops_opening.artwork_week_pipeline import week_pipeline

SUBMITTED = {"pending", "in_progress", "returned", "delivered"}
STATES = SUBMITTED | {"unconfirmed", "not_required", "unknown"}


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(value) if isinstance(value, str) else value


def _cohort(products, as_of, week_start):
    unique = {}
    for record in products:
        opened = _date(record["opened_on"])
        sku = record["sku"].strip().casefold()
        if not sku or not week_start <= opened <= as_of:
            continue
        if sku in unique and unique[sku]["opened_on"] <= opened:
            continue
        row = {field: _date(record.get(field)) for field in
               ("opened_on", "purchased_on", "submitted_on", "assigned_on", "delivered_on")}
        future = {field for field, value in row.items() if value and value > as_of}
        for field in future:
            row[field] = None
        state = record.get("artwork_state")
        row.update(sku=record["sku"].strip(), state=state if state in STATES else "unknown",
                   purchase_requested=record.get("purchase_requested"),
                   requested_on=_date(record.get("requested_on")), future_dates=future,
                   arrival_progress=record.get("arrival_progress"),
                   artwork_master_present=record.get("artwork_master_present"),
                   arrival_status=record.get("arrival_status") or "unknown",
                   arrival_source_available=record.get("arrival_source_available", True),
                   inference_source_available=record.get("inference_source_available", True),
                   trace_reason=record.get("trace_reason"),
                   received_on=_date(record.get("received_on")), expected_on=_date(record.get("expected_on")),
                   inferred_expected_on=_date(record.get("inferred_expected_on")))
        row["has_submission"] = state in SUBMITTED or bool(
            row["submitted_on"] or row["assigned_on"] or row["delivered_on"])
        unique[sku] = row
    return list(unique.values())


def _counts(rows, as_of):
    counts = {key: 0 for key in ("opened", "purchased", "submitted", "delivered", "in_progress",
                                 "pending", "returned", "not_required", "unknown",
                                 "await_purchase", "await_submission")}
    for row in rows:
        state = row["state"]
        counts["opened"] += 1
        counts["purchased"] += bool(row["purchased_on"] and row["purchased_on"] <= as_of)
        submitted = row["has_submission"]
        counts["submitted"] += submitted
        counts["delivered"] += state == "delivered" or bool(row["delivered_on"])
        if state in ("pending", "in_progress", "returned", "not_required", "unknown"):
            counts[state] += 1
        elif not submitted and state == "unconfirmed":
            counts["await_submission" if row["purchased_on"] else "await_purchase"] += 1
    return counts


def _procurement_flow(rows, as_of):
    ordered = [row for row in rows if row["purchased_on"]]
    without_po = [row["purchase_requested"] for row in rows if not row["purchased_on"]]
    awaiting = None if None in without_po else sum(without_po)
    summary = {"ordered": len(ordered), "awaiting_order": awaiting,
               "requested": None if awaiting is None else len(ordered) + awaiting}
    arrivals = dict.fromkeys(("received", "not_arrived", "partial", "unknown"), 0)
    artwork = dict.fromkeys(("submitted", "not_required", "ready", "artwork_unknown"), 0)
    if ordered and not any(r["arrival_source_available"] for r in ordered):
        return {**summary, **dict.fromkeys(arrivals), **dict.fromkeys(artwork), "unknown": len(ordered)}

    for row in ordered:
        
        
        progress = row["arrival_progress"]
        if not row["arrival_source_available"] or progress not in arrivals:
            progress = "unknown"
        received_on = row["received_on"]
        if progress == "received" and received_on and not row["purchased_on"] <= received_on <= as_of:
            progress = "unknown"
        arrivals[progress] += 1
        if progress != "received":
            continue
        state = row["state"]
        if row["has_submission"]:
            artwork["submitted"] += 1
        elif state == "not_required":
            artwork["not_required"] += 1
        elif state == "unconfirmed" and row["artwork_master_present"] is True:
            artwork["ready"] += 1
        else:
            artwork["artwork_unknown"] += 1
    return {**summary, **arrivals, **artwork}


def build_week_forecast(products, as_of, *, weekly_demand=None):
    """Only products opened in the current Shanghai calendar week through the query date."""
    if weekly_demand is not None and (type(weekly_demand) is not int or weekly_demand < 1):
        raise ValueError("每周美工需求须为正整数 SKU")
    start = as_of - timedelta(days=as_of.weekday())
    rows = _cohort(products, as_of, week_start=start)
    counts, flow = _counts(rows, as_of), _procurement_flow(rows, as_of)
    pipeline = week_pipeline(rows, start, as_of, weekly_demand)
    if counts["unknown"]:
        for key in ("submitted", "delivered", "in_progress", "pending", "returned",
                    "not_required", "await_purchase", "await_submission"):
            counts[key] = None
    return {"counts": counts, "procurement_flow": flow, "week_pipeline": pipeline}
